# ROGUE-PLAN · 「肉鸽牌局」立项与过夜施工清单

> 2026-11-13 立项（游戏冻结已解除，见 `docs/ISSUES.md` 第六节同日条目）。
> **2026-11-15 状态：P0–P11 已完成并并入 `main`（merge `e2813ff`），未部署服务器。** 施工期在 `rogue-dev`；合并后主线即唯一代码源。
> 本文是唯一施工依据：规格在此冻结。**改规格 = 先改本文 + 复跑 `tools/deck_sim.py`**，子 agent 不得临场重开设计讨论。
> 定位：一夜无人监督跑完 P0–P5，产出**可玩、可测、数值自洽的垂直切片**。打磨项标 ⏳（时间富余才做）。

---

## 0. 已冻结的设计决定（全体 agent 必读，不得重开）

| 决定 | 内容 | 依据 |
|---|---|---|
| 玩法骨架 | 扑克牌型 roguelike（Balatro 式）：抽 8、每关 4 手出牌 + 3 次弃牌、**每手出 1–5 张**（红队 2026-11-14 拍板口径，与 Splash「不满 5 张」/Half「≤3 张」自洽）、5 个小丑槽、伤害 =（牌型筹码+牌面筹码+加成）×（牌型倍率+加成）×乘倍率 | 对话拍板 2026-11-13；张数口径红队定稿 |
| 牌型表 | 高牌 5×1 / 对子 10×2 / 两对 20×2 / 三条 30×3 / 顺子 30×4 / 同花 35×4 / 葫芦 40×4 / 四条 60×7 / 同花顺 100×8；**秘密牌型（2026-11-15）**：五条 120×12 / 同花葫芦 140×14 / 同花五条 160×16（Balatro wiki 原值）；牌面筹码 2–10 面值、JQK=10、A=11 | balatrowiki.org 真实值 |
| 关卡曲线 | 9 关三章 = Ante1–3 真实值：`300/450/600、800/1200/1600、2000/3000/4000`；通关后无尽层每章基数 ×2.5 | 同上 |
| 经济 | 起始 $4；过关奖励 $3/$4/$5 + 剩余出牌每手 $1；利息每 $5 得 $1、单关上限 $5；重掷 $5 起每次 +$1 换店重置；小丑定价 Common $2–6 | 同上（弃牌基础不返钱） |
| 星球卡替身 | **不做塔罗/星球牌面**；商店放一个「升级牌型」按钮：花钱给某牌型 +10 筹码 +1 倍率（价格 $6，每级 +$2）。成长轴全靠它 + 小丑 | 本会话拍板（功能牌后置） |
| 防伪架构 | **服务端逐手权威判定**：牌堆 seed 在服务端、出牌/弃牌/买牌全部服务端结算，前端纯渲染。**不做前端模拟 + 提交重放**（回合制算分是微秒级，无延迟压力） | 本会话架构拍板 |
| 内容 | v1 = **51 张小丑**（附录 A 61 张 Common 排除 9 张 ✂ 卡与 Fortune Teller；「52」是早先口算误差，2026-11-14 修正），**数值逐字照抄**、不得自创；75 张群友表情包按梗映射（P0-1 产出）。**75 张全覆盖路线**：SSR（约 12–15 张）= v2 从 wiki 拉 Uncommon/Rare 真实数值补齐 + 信物位 | 用户拍板（2026-11-13 追问后由 20 扩为全量） |
| 命名 | **定稿（2026-11-14 用户拍板）**：游戏名「肉鸽牌局」，花色 ♠摸鱼 / ♥电动 / ♣复读 / ♦下班（P6-0 已全局落地） | 用户拍板 |
| 范围红线 | 不动股票、不动现有游戏的行为、不合 main、不部署服务器；`js/boot.js` 只许加 import 行 + showView 分支；`js/store.js` 尽量不碰 | 用户拍板 + ARCHITECTURE 守则 |
| 积分口径 | **已拍（2026-11-13 用户选默认档）**：每过一关 +5（走 `grant_solo` 共享日预算与曲线）、通关三章一次性 +25、无尽层每层 +10；`st_max rogue_best_depth` 记最深层数；`board=rogue` 榜单按最深层数。数值进代码常量 | 用户拍板 |
| 手牌上限 | **不设硬上限**（2026-11-15 复核 Balatro wiki：Cryptid 可以把牌塞到超过 hand size，属原版体验）；无限复制由「愚者只复制上一张塔罗/星球卡」的牌效果修复解决，不靠隐藏 cap。随机目标/轨道标签只用基础 9 型，秘密牌型不参与随机目标 | 用户拍板 + Balatro wiki |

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
| G7 | `node tools/preview_conformance.js` | P6-1 选牌预览 ↔ rogue_core 黄金向量对拍（tools/preview_vectors.json：51 张 + 触发顺序专项 + 牌型全表），全绿 |

测试纪律：一切测试跑 `GQ_PLAYLOG` 临时库（历史上两次生产 plays.db 被测试数据污染的教训，见 ISSUES §八）。

## 3. 阶段清单

依赖图：`P0 → [P1 引擎] ∥ [P3 前端脚手架（对冻结 API 契约开发，用 mock 数据）] → P2 服务端 → 联调 → P4 → P5`

### P0 设计收敛（≈1h，2 agent 并行）

- [x] **P0-1 小丑映射表**：附录 A 61 张里**全量落地 51 张**（排除 9 张 ✂：8 Ball、Superposition、Hallucination、Red Card、Credit Card、Egg、Swashbuckler、Golden Ticket、Riff-Raff，外加 Fortune Teller）。每张绑定一个表情包编号（`data/stickers.json`，75 张），梗名与描述用群内语境。**数值与触发条件逐字照抄附录 A，只换名字和牌面**。~~子 agent 产出~~ **2026-11-13 改由主 agent 亲自产出**（两次重派均 15 分钟零活动卡死，坑记 ISSUES §八）。产出 `data/rogue_jokers.json`，映射理由在 `note` 字段，命名 3 套候选在晨报。
      产出：`data/rogue_jokers.json`（schema 见 §5 扩展词表）+ 映射理由写进文件 `note` 字段。验收：逐条与附录 A 对得上 + 效果能被 §5 词表表达，表达不了就在报告里列出来给替换建议，**不许硬造机制**。
- [x] **P0-2 红队审查**（Explore，只读）：2026-11-14 完成。结论：**无指数失控 combo**（乘区封顶 ×24，与 Balatro 原版同级）、**经济无滚雪球通道**（全开理论上限 ≈$50/关，务实 $20–30，留 sim 观察）、**51/51 全部可表达零超纲**。必修 5 条（出牌张数口径 P0 + retrigger 挂点/card_scored 交错序/growth 实例状态/Reserved Parking held 时机 4×P1）已全部落进 §0/§5/附录 B.1；P2 六条打包 pin 同批落。
- [ ] **P0-3 UI/交互规格**：竖屏三区（上：关卡血条与分数；中：小丑槽与已出牌；下：手牌 + 出牌/弃牌大按钮）、点选/再点取消、无 hover 依赖、动效清单（伤害飘字、倍率滚动、震屏、顿帧、商店入场）。回填本文 **附录 B**。

### P1 引擎与数值（≈2.5h；core 先行，sim 随后；同时 P3 脚手架并行开工）

- [ ] **P1-1 `gq/games/rogue_core.py`**：纯函数模块，**零 I/O 零路由**（白名单只许标准库）。内容：seed 洗牌（服务端 SECRET 参与派生，玩家不可预测）、发牌、牌型判定、算分（**全整数**）、小丑触发（固定顺序见 §5）、商店生成（2 小丑 + 重掷价，seed 派生）、无尽层基数推进。
- [ ] **P1-2 `tests/rogue_tests.py`**：黄金向量——**51 张小丑每张至少 1 条** + 触发顺序专项 ≥10 条 + 牌型判定全表 + 洗牌确定性（同 seed 同序）+ jokers.json 词表合法性校验。开头 `sys.path.insert(0, 项目根)`，跑临时 `GQ_PLAYLOG`。
- [x] **P1-3 `tools/deck_sim.py`**：离线 Monte Carlo（复用 rogue_core），贪心策略玩家（出当前最高分手、弃牌拉向高分手、钱够才重掷、买强度提升最大的件）。`--quick`（1000 局）/ `--full`（10000 局）。输出：三章通过率、小丑选取率、单关伤害分布、平均时长、破产率。
- [x] **P1-4 数值标定**（拍板 0.8，C.2 三条测试同步已做，178 全绿）：调血量乘数（唯一精调旋钮）使三章通过率 ≈ 85%/55%/30%，选取率最高/均值 <2。结果回填 **附录 C**。**6h 时仍未收敛 → 触发 §6 降级**。

### P2 服务端（≈1.5h）

- [x] **P2-1 `gq/games/rogue.py`**：会话存 `data["rogue"]["sessions"]`（TTL 3h、MAX_SESSIONS 上限最久淘汰，照 `gomokuai` 惯例；**不塞大日志进 state.json**，state 只存紧凑局面）。路由按 §5 API 契约实现，模块底部 `register("rogue", routes=…, state_fn=…)`（单人游戏，不进 ROOM_GAMES）。
- [x] **P2-2 结算接入**：`grant_solo`（`rogue` 渠道）、`st_max rogue_best_depth`、`check_ach`、`add_report`、`log_play`；门禁：匿名只读看榜、开局/操作需注册（对齐 `REG_ONLY_POSTS` 口径，在 app.py 加一行）。
- [x] **P2-3 榜单**：`app.py` leaderboard 链加 `board=rogue` 分支（最深层数）；`/api/rooms` caps 表**不加**（非房间游戏）。
- [x] **P2-4 `regress.py`**：`COPY_FILES` 补 `data/rogue_jokers.json`；分支上重存基线。

### P3 前端（≈3h，最大不确定性；保可玩再保好看）

- [x] **P3-1 `js/rogue.js`** + `index.html` 加 `<section id="view-rogue">`：手牌点选/出牌/弃牌、小丑槽、商店（买/升级/重掷）、战况数字。对 §5 API 契约开发，P0 期间用内嵌 mock 数据先行。
- [x] **P3-2 卡面**：小丑 = `stickers/NN.webp` + 名字 + 效果一句话；扑克牌 = 纯 CSS 卡片（花色用文字/符号，**不用 canvas**）。
- [x] **P3-3 `js/boot.js` 接线**：只加一行 import + showView 一个分支；**首页入口卡今晚就上（已拍板）**——按 INDEX「首页配色 v3」注释块的推导光谱规程补 nth-child 梯子（加卡必读，卡色是推导的不是手挑的）。
- [x] **P3-4 动效**（P0 全做 + P1 做 8/9；⏳ P2 级：完整顿帧/补牌翻入/商店 stagger/封面 未做）：伤害飘字、分数滚动（rAF 计数器）、暴击顿帧、震屏、死亡/通关过场。全部 CSS transform + JS 计数，不引库。服务端 `play` 回包带 `breakdown`（逐张加成明细）供动画驱动。
- [x] **P3-5 手机**（⏳ 音效未做）：390 宽竖屏实测；局内**不轮询** `/api/state`（回合制，每次操作回包即最新状态）；音效 ⏳ 复用 `core.js` AudioContext 振荡器（出牌/暴击/爆杀三档）。

### P4 测试与验收（≈1.5h）

- [x] **P4-1 HTTP E2E**（隔离实例 + 临时日志库）：注册 → 开局 → 打两手 → 弃牌 → 进商店买小丑 → 升级牌型 → 打完一关 → 通关三章 → 结算积分入账逐分核对 → 匿名开局 403。
- [x] **P4-2 浏览器实测**（G6）：手机视口真渲染一整关；信任级点击被拦截时用合成事件/`el.click()`（麻将批教训）。
- [x] **P4-3 质量门 G1–G6 全绿**；`validate.py` 架构卫生确认 rogue 层 import 合法。
- [ ] **P4-4 成就** ⚖（**延后**：check_ach 挂点已留，rg_ 三枚成就下批做，晨报登记）：3 枚（首胜 / 无尽 5 层 / 单手伤害 ≥5000），id 前缀 `rg_`。
- [ ] **P4-5 段位** ⏳：`tier_fn` 可延后，不留半成品（要么做完要么不注册）。

### P5 交付（≈0.5h）

- [x] **P5-1 分阶段 commit**（P1/P2/P3/P4 各至少一个，信息 `rogue: …` 前缀），推 `rogue-dev` 到 origin。
- [x] **P5-2 晨报**：按 §7 模板回填 `docs/ISSUES.md` 本批次条目下（完成项/降级项/模拟器指标/复现命令/遗留清单）。
- [x] **P5-3 不合并 main、不部署**（已遵守）。等用户验收后再议。

### P6 信息与收藏批（2026-11-14 用户拍板，拍板三口：收藏=买过即解锁 / 牌组矩阵=B 档联动高亮 / 选牌预览=前端本地算零接口）

- [x] **P6-0 命名落地**：花色定稿 ♠摸鱼 / ♥电动 / ♣复读 / ♦下班（游戏名「肉鸽牌局」不变），全局替换 data/rogue_jokers.json（meta.suits/desc/note）+ rogue_core docstring + ROGUE-PLAN §5 + 前端涉花色文案；**数值零改动**。
- [x] **P6-1 JS 选牌预览 + G7 对拍**（81/81 亲自复跑）：js/rogue.js 增 rgPreview(选中集)——牌型判定 + handLevels + 牌面筹码 + 确定性小丑（static/hand_contains/card_scored/held_card/scaler/growth 现值/target）全精确；chance→期望、random→区间（UI 标注）；**零网络请求**，权威仍是出牌回包。G7：tools/gen_vectors.py（core 生成黄金向量 JSON）+ tools/preview_conformance.js（node 对拍 rgPreview，51 张 + 顺序专项）→ 进 §2 质量门。
- [x] **P6-2 牌型面板**（9 行实测）：计分区下「牌型 ▼」弹层，9 行（等级/名/筹码×倍率/#handTypeCounts）；行点开说明+示例牌（JS 静态常量）。
- [x] **P6-3 收藏图鉴**（0/51 灰问号实测）：`data["rogue"]["dex"]={pid:[jokerId...]}`，buy 成功写入；GET /api/rogue/dex → {dex, me:{bestDepth}}；前端网格 51（解锁=贴图+名+desc，未解锁=灰?），进度 N/51。
- [x] **P6-4 牌组矩阵 B 档**（44 张矩阵+高亮说明实测）：state 下发 deckMx（13×4 计数）；「查看牌组」弹层；高亮随选中集联动（同花→主花色行 / 顺子→可连点数列 / 对子→同点列），纯前端。
- [x] **P6-5 hover 增强 + 局外战绩**：hover 全包 @media(hover:hover)；局外首屏显示 bestDepth。

**P6 服务端契约**（P2 层增量， rogue.py 一个人认领）：state 补 `handTypeCounts` / `curTarget` / `deckMx`；jokers 展开加 `eff`（该卡 data/rogue_jokers.json 结构化条目原样，供 JS 预览机器读取——desc 是给人看的，机器读不了）；新 GET /api/rogue/dex。


## P7 深化批（2026-11-14 立项，用户拍板「全做」；**等 HY4 美化 + 算分审计 agent 回来后开工，暂不排期**）

> 背景：用户实玩到 12~14 层反馈「变数不多，全看商店刷出什么小丑」。调研自 balatrowiki.org（塔罗 22 / 星球 9+3 / 幻灵 18 / 标签 24 / Boss 词条 23+5 / 增强·版本·蜡封全表已拉，2026-11-14）。数值全部照抄 wiki 原表，与 P6 同纪律。

| 批 | 内容 | wiki 依据 | 量 |
|---|---|---|---|
| P7-1 | **跳关 + 标签**：小盲/大盲可跳（Boss 不可跳，照原版），跳过=放弃该关入账、换随机标签。v1 池 8 个：投资（Boss 击破 +$25）/ 优惠券（下一店免单）/ 杂耍（下一关手牌 +3）/ D6（重掷从 $0）/ 轨道（随机牌型升 3 级）/ 经济（钱翻倍 ≤$40）/ 双倍（复制下个标签）/ 速度（每跳过 +$5） | Tags 页 | 1 天 |
| P7-2 | **Boss 词条**：每章 Boss 随机抽词条、轮完才重复。v1 池 10 个（**定向反制对子流**）：The Eye 禁重复牌型 / The Mouth 只许一种牌型 / The Psychic 必须打满 5 张 / The Arm 打出牌型降 1 级 / The Flint 基础筹码倍率减半 / The Water 0 弃牌 / The Manacle 手牌 -1 / The Wall 血量 4× / The Needle 只有 1 手 / The Tooth 每张牌 -$1 | Boss_Blinds 页 | 1–1.5 天 |
| P7-3 | **消耗品槽 ×2 ⚖（默认 2，用户未异议）**：商店「升级牌型」按钮改造为随机星球卡（Pluto 高牌 +1/+10 … Neptune 同花顺 +4/+40，原表）；塔罗子集 8~10 张（星/月/日/世界改花色、女皇/教皇牌面增强、力量升点、隐士钱×2≤$20、节欲卖小丑≤$20、愚者复制）；商店补充包 3 选 2 | Tarot/Planet 页 | 2–3 天 |
| P7-4 | **增强/版本/蜡封**（牌卡结构 {r,s,enh,seal,ed}）：增强 Bonus +30/Mult +4/玻璃 ×2 自毁1/4/金 held $3；版本 箔 +50/全息 +10/多彩 ×1.5/**负片 +1 小丑槽**；蜡封 金=计分得$3/红=重触发/紫=弃牌生成塔罗 | Enhancements 页 | 2 天 |
| P7-5 | **幻灵 4 张**（高风险高回报）：Immolate 毁5张+$20 / Sigil 全手牌同花色 / Cryptid 复制2张 / Black Hole 全牌型+1级 | Spectral 页 | 0.5 天 |

**P7-0 前置任务：数学解算定关卡数（用户拍板要求）**
- 用户口径：小丑牌 16 关、顶配 8.6e20——我们也要「从数学上解出最高值与概率，反推关卡与 Boss 数量，打穿后进无尽」。
- 做法（deck_sim 扩展，econ_sim 同定位）：
  1. **闭式上限**：当前 51 小丑 + 满级牌型 + 满配加成的单手理论最高分逐项推演；
  2. **无尽生存曲线**：模拟到破产/击破失败，输出「深度 N 的通过概率」分布；
  3. **反推主局关卡数**：主局最后一关的 blindReq 应落在「优秀构筑稳定可过、普通构筑大概率不过」的区间（通过率 30~50%），关数与 Boss 词条池规模同步定；
  4. **P7 内容落地后重跑**（塔罗/星球/增强会抬高上限，数字以落定后的 sim 为准）——**关卡数在 P7 全部内容就绪后拍板**。
- 现状参考（0.8 档）：bot 无尽最深 19 层、最高单手 25,650、最高总分 33.9 万 → 当前天花板约 ante 5~6；P7 内容会显著抬高，**不提前拍数字**。

### P7-6 抽卡联动（2026-11-14 用户追加拍板；进场门槛与池子过滤 ⚖ X=40 为默认可调）

- **进场门槛**：拥有表情包 ≥ **40 张**才能开肉鸽局（不足 403 带「还差 N 张」引导去抽卡）。数学依据：75 张 = 非 SSR 33 + SSR 42；按 12k 积分 ≈ 660 抽、UP 池 SSR 10% 概率估算，非 SSR 33 张**必得**、SSR 期望集齐 ~33 张 → 期望拥有 ≈ 66/75（88%）；用户实测口径 60~70%（45–52）——X=40 让绝大多数老玩家直接过线、新玩家有明确抽卡目标。过线者的小丑池 ≥ 51∩拥有 ≈ 30+ 张（51 张 v1 映射中 30 张落在非 SSR 贴纸上，必得）。
- **局内池 = 玩家已拥有的表情包 ∩ 51 张映射表**：没抽到的贴纸对应小丑本局不出现（图鉴/收藏页天然显示缺哪些）。后续新增表情包 → 映射到 v2 未做的小丑（SSR 档），收集即扩池，管线自然。
- **商店池规则（wiki 查证）**：Balatro 原版是**有放回**——没买的/卖掉的小丑同局还会出现，只是 150 张池大所以少见（Showman 才强制 duplicates）。我们池子小（~30），有放回会频繁撞脸 → **偏差拍板：我们做无放回**（每张每局至多出现一次，卖出也不回收进池）——单局变数更大，与「变数不多」的抱怨直接对应；偏离原版已在此记录原因。
- 前置：dex（P6-3 已有 owned 数据）+ gacha owned 集合打通；无放回 = core `_shop_pair` 加 per-run seen 集合。

**第一期合入（2026-11-14）**：rogue-dev 已 --no-ff 合入 main（4144d12，31 文件 +12,614 行，含游戏股会话既定改动——用户确认指引合入），main 上的最终门：185 测试/G7 81/validate 全绿。**服务器未部署**（部署走 DEPLOY.md 流程，等用户指示）。

### 第一期延后清单（2026-11-14 用户拍板「记录免忘」，**P7 全部做完后再来拍板做不做**）

| 项 | 现状 | 备注 |
|---|---|---|
| ~~rg_ 成就~~ **已落地（2026-11-15；2026-11-17 铭牌四档化）** | 普通三枚：**第一次掀桌**（打穿三章）/ **不下班的人**（总第 14 层）/ **爆分选手**（单手 ≥5000）；**铭牌四档**：铜=五子棋「执白传说」、银=肉鸽「百万亿俱乐部」100 万亿、金=肉鸽「垓秒之外」1 垓（10^20）、彩虹=肉鸽「可观测宇宙的序章」1 秭（10^24）；麻将 12 枚稀有役保持金档。理论无上限（无尽/负片/成长计数）；实测 5 槽完美手约 3.5×10^24，8+ 负片可到 10^32，故 **10^32 不设档**（仅理论，避免出无人可达的第五档） | 统计 `rogue_clear3` / `rogue_best_depth` / `rogue_max_hand`；档位表 `gq/points.py::ACH_TIERS` |
| 段位 tier_fn | 未做（预案：不留半成品，要么做完要么不注册） | 需先攒真人对局数据定阈值 |
| 音效（WebAudio 振荡器三档：出牌/暴击/爆杀） | core.js 振荡器现成 | 纯前端 |
| P2 级动效（完整顿帧 / 补牌翻入 / 商店 stagger / 封面 A20） | P0/P1 级已做 | 封面在 cover.js 体系 |
| 花色阵营旗手贴图微调 | 未做 | ♣复读=绊倒猫、♥电动=加班版自信，语义与新花色名不贴；换贴图零数值改动 |
| 弃局不结算 → 是否改「离开也算完」 | 有意设计（防刷，TTL 3h 回收） | **用户未表态**，需要拍板 |
| SSR v2（约 42 张 SSR 贴纸 → Uncommon/Rare 真实值小丑 + 信物位） | v1 已用 51 张（含部分 SSR 贴纸作牌面）；v2 补齐至 75 全覆盖 | 从 wiki 拉 Uncommon/Rare 真实值，禁自创 |
| 跳关标签完整版（Balatro 24 种只上了 8 个；Showman 强制 duplicates 等） | v1 池 8 个 | P7-1 落地后按玩家反馈扩 |
| 牌组矩阵 C 档（出牌历史轨迹） | 已否决（信息过载） | 列此仅备忘，翻案需用户提出 |
| 审计 866 条验证向量回填 tests/rogue_tests.py | 现有 185 条在守 | 可选加固，审计 agent 已产全量向量 |

### P7-3.5 牌堆/弃牌堆修正（2026-11-14 用户实报后落地）
- 问题：v1 出牌/弃牌「立刻回牌堆底」（同盲注可再抽到），与 Balatro 不符（原版进弃牌堆、抽空才洗回）。
- 修法：会话加 `discardPile`/`reshuffleNo`；`_push_bottom` 改为进弃牌堆；`_deal` 在牌堆空且弃牌堆非空时按 seed 派生洗回（`reshuffle-<n>` 锚点，可重放）；弃牌堆随盲注重置。牌组矩阵只数真实牌堆（弃牌堆算「已摸走」），图例已更新。
- 验证：431 测试全绿（改写 2 条旧断言 + 新增洗回确定性组）；HTTP 实测 deckLeft 44→42→39 与矩阵合计一致；G7 102/102。注：52 张牌单盲注最多抽 35 张，洗回为安全网（牌堆被吊人等削薄时才触发）。

### P7-3.6 消耗品卖出（2026-11-15 用户问「塔罗能卖么」）

- 原版口径：所有消耗品都能卖；卖价 = 基础买价 ÷ 2 向下取整、最低 $1（Balatro Wiki 公式）。塔罗/星球基础价 $3 → 卖 **$1**；幻灵基础价 $4 → 卖 **$2**。
- 规则：盲注/商店阶段随时可卖（原版同款，卖出即腾槽）；只换钱，**不触发卡面效果、不记 tarotsUsed/planetsUsed、不覆盖 lastConsumable**（愚者仍复制上一张「用过」的牌）。
- 接口：复用 `POST /api/rogue/use`，带 `sell:true`；回包 `{state, shop?, sold, detail}`。state 的 consumables 每张补 `sellV`（服务端算价，前端只显示）。
- UI：消耗品详情弹层底部「卖 $1 / 使用」双按钮；卖出=（危险语义红边），使用=主按钮；卖后关弹层、Toast「已卖出 X · +$N」。

### P7-3.7 旧会话补牌型等级键（2026-11-15 线上 500）

- 现象：`f690ddb` 加 3 个秘密牌型后，重启前创建的旧会话 `handLevels` 只有 9 键；玩家用星球升级秘密牌型或打出五条时 `_gain_hand_level` / `score_play` 直接下标 `KeyError: 'five_of_a_kind'` → 500。
- 修法：`rogue_core.ensure_hand_levels(sess)` 补齐缺失牌型（现值=基础值，`handLevelNums` 补 1）；`rogue.py:_sessions()` 每次载入统一调用，`_gain_hand_level` / `score_play` 再各自兜底一层。老会话不需要迁移 state。
- 验收：`t_hand_levels_compat` 锁三条路径（载入补齐、不经过载入直接打五条、直接升级同花葫芦）；rogue 982 / scenario 140 / G7 194 / regress 201 / validate 全绿。

### P7-5.1 销毁/玻璃副本修正（2026-11-15 用户实报）

- **连续献祭死局**：两张 Immolate 把 8 张手牌烧空后没有牌可出；Balatro 原版规则是「销毁到手里最后一张也没了就自动补牌，手里还有牌则不补」。服务端 `use_consumable` 在盲注阶段发现手牌为空时立即 `_deal` 补回；空手牌时 `no_legal_play=true`，前端提示可认输。
- **玻璃灵魂锁链**：原先 `_remove_card_forever` 按 `r:s` 写 `removed=true`，同点同花的隐生副本会一起消失。改为 `removed_n` 按副本数计数：每碎一张只扣 1，剩余副本保留玻璃；烧到最后一张才写 `removed=true`（旧存档兼容）。`deck_total`/`cards_removed`/`_new_deck` 全部按副本数计算。
- 验收：`t_immolate_repeat`（8→3→8、空手牌 noPlay）与 `t_glass_copies`（5 张 A♥ 碎 3 张剩 2 张仍玻璃、重洗只重建 2 张）锁死。

### D1 牌组选择（2026-11-15 用户拍板六套）

- 范围：**普通 + 红/黄/蓝/黑/彩绘** 六套，全部可选、不做解锁；其余九套依赖 voucher / 特殊牌堆 / Double Tag / 等离子算分，未实现机制不进 v1。
- 数值（Balatro 原表）：普通无修正；红每关 +1 弃牌；黄开局 +$10；蓝每关 +1 出牌；黑 +1 小丑槽 / 每关 -1 出牌；彩绘手牌 +2 / 小丑槽 -1。
- 数据：`data/rogue_decks.json` 的 `decks` 列表，`effect` 只用 `deck_stats`，`param` 键限 `hands/discards/hand_size/joker_slots/money_start`（**D2b 已扩到全量并新增 `consumable_slots` 与起始物/牌堆构成等可选字段，见下节，以 D2b 为准**）；引擎零 I/O，开局 `new_session(dcfg=..., deck=id)` 定格 `deckId/deckDef`。
- 接口：`POST /api/rogue/new {deck}`（未知 id → 400，缺省 normal）；`POST /api/rogue/decks → {decks:[...]}`；state 补 `deck` 对象。
- UI：开局页「牌组」入口 → 弹层六宫格（**D2b 起为 normal + 15 套，按服务端列表动态渲染**）；选中态持久化 `localStorage.gq-rogue-deck`，对局侧栏显示当前牌组。旧会话无 `deckDef` = 普通牌组，所有 `deck_param` 返回 0。
- 门票：`jokers` 槽位显示走 state.jokerCap；黑/彩绘的容量修正必须与 `_can_add_joker` 同源，禁止前端另算。验收见 §13 清单。

### D2 精彩一手 · 单次最高伤害（2026-11-15 用户拍板）

- 目标：不只记「最深」，再给爆发 build 一个可见目标；每人保存一手**最佳出牌**，把构筑与计分过程展示出来，供别人学/抄/分享。不做录像回放。
- 快照：`rogue_play` 在出牌前抓小丑（id/name/sticker/版本/成长值）、牌型等级、牌组、章节/层数；出牌后用服务端 `breakdown` + 实际打出的牌组装 `maxHandHl`。不存 seed；breakdown 超 40 条只留前 39 + 最后一笔。
- 落库：终局结算时若本局 `maxHand` 超过 `st.rogue_max_hand`，写 `st.rogue_max_hand_hl = 快照`；旧记录只有 `rogue_max_hand`、没有快照的，前端显示「旧记录 · 没有构筑快照」。
- 接口：`GET /api/leaderboard?board=rogue_hand` 返回 `{name,score,hl}`，按 score 降序取前 8；`POST /api/rogue/dex` 的 `me` 补 `bestHand` / `bestHandHl`（个人最佳一手）。
- UI：开局页排行榜加「最深抵达 / 最高伤害」双 tab；最高伤害行点开「精彩一手」弹层（手牌、构筑、等级、计分流水）；开局页显示自己的最佳一手；弹层有「复制打法」纯文本。
- 兼容/安全：快照全由服务端生成，仅公开玩家可见的牌/小丑/牌组；旧数据不补造。存储上限 = 每个玩家一条，不保存所有操作。

### V1 Voucher 信物（2026-11-16 立项施工；§8.1 缺口 #1 落地）

- 目标：Voucher 全框架数据驱动——**后续新增/调整 Voucher 只改 `data/rogue_vouchers.json`，不改引擎/路由/前端逻辑**。
- 数据：`data/rogue_vouchers.json` 的 `vouchers[]` = Balatro 全 32 张（16 对基础+升级，wiki 2026-11-16 原表：基础与升级都 $10，1.0.0h 口径）。字段 `id/name/desc/cost/effect/param/tier/up/req/note`；tier=2 的 `req` 指向基础版 id（基础版持有后才上架），`up`/`req` 成对互指。
- effect 词表（引擎 `rogue_core.py`「Voucher」实现段；**词表外 effect 的卡不上架**——数据先行，引擎补词表即亮）：`mod`（hands/discards/hand_size/joker_slots/consumable_slots，加算）｜`interest_cap`（取最大）｜`reroll_base`（加算）｜`shop_slots`（加算）｜`shop_discount`（取最大，全场含 Voucher 自身与卖价）｜`edition_rate`（取最大）｜`kind_weight`（货架+包类型频率，取最大）｜`pack_mix`（奥术池并入幻灵）｜`pack_planet_first`（天界包首张钉最常打牌型星球）｜`planet_held_xmult`（消耗品区星球给对应牌型每手 ×1.5，逐张可叠）｜`boss_reroll`（重骰价格钉 cost / 次数上限 +extra）｜`none`（Blank）；引擎位已留未用：`pack_cost`/`pack_size`。
- 会话字段：`vdefs`（开局定格快照）/ `vouchers`（已持有，买了永久生效、无槽位不可卖、持有即出池）/ `vouchNo`（只在开店 +1：**付费重掷不换 Voucher**，Balatro 同款）/ `shopVoucher`（本店在售位）。购买复用 `POST /api/rogue/shop {action:"buy", arg:<voucherId>}`，**无新路由**。
- state 增量：`vouchers`（已持有展开，带机器读集 effect/param）+ `consCap`（消耗品槽容量）；shop 增量：`voucher`（在售信物）+ `rerollBase`（重掷起价）+ 全场商品价格服务端已按折扣折算；jokers 的 `sellV` 同步吃 Liquidation 折扣。
- UI：商店货架第 4 位「信物卡」（价格+desc+买入按钮）+ 侧栏/盲注仪表「VOUCHER · 信物」面板（紫罗兰徽章，悬浮/点按气泡，同标签手感）；旧会话载入补 `vdefs` 快照（同 tagDefs 兜底），下次进店即有位。
- 休眠 4 张（数据在案不上架）：Magic Trick/Illusion（依赖商店扑克牌）、Hieroglyph/Petroglyph（-1 Ante 动主局 9 关结构）。
- 本地化偏离（note 字段同步）：Overstock 只扩小丑货架位；Telescope/Observatory/Omen Globe 按本站补充包/消耗品结构映射；Director's Cut/Retcon 在本站既有 Boss 重骰（每 Ante 2 次 $15 起）上做减价/加次数。
- 验收：`tests/rogue_tests.py` V1 组 12 个测试函数（数据表 32 张/词表/配对 + mod/经济/商店/磨光/商人/补充包/天文台/Boss 重骰/上架与购买/服务端路由/旧会话兼容/前端静态检查）；四门禁全绿（validate / rogue 1253 / scenario 141 / regress 204 零漂移）。

### S1 Stake 赌注难度（2026-11-17 立项施工；§8.1 缺口 #3 落地）

- 目标：Stake 全框架数据驱动——**后续新增/调整难度档只改 `data/rogue_stakes.json`，不改引擎/路由/前端逻辑**（同 V1 纪律）。
- 数据：`data/rogue_stakes.json` 的 `stakes[]` = Balatro 全 8 档（White/Red/Green/Black/Blue/Purple/Orange/Gold，balatrowiki.org 2026-11-17 原表：White 基准 / Red 小盲不给奖励 / Green 目标分加压 / Black 永恒贴纸 / Blue -1 弃牌 / Purple 二次加压 / Orange 易逝贴纸 / Gold 租借贴纸）。字段 `id/num/name/desc/color/effect/param/note`；**累积式**——选第 N 档 = num≤N 的全部档位修饰符生效，每档只写自己的增量。
- param 词表（引擎 `rogue_core.py`「Stake 赌注难度」实现段；词表外键忽略——数据先行，补词表即亮）：`blind_reward`（过关奖励绝对覆盖，small/big/boss，阶梯序后者覆盖前者）｜`blind_scale`（目标分乘比 {ante:[num,den]}，按 Ante 乘算、阶梯累积相乘；ante>8 沿用 8）｜`discards/hands/hand_size/joker_slots/money_start`（加算）｜`reroll_base`（重掷起价加算）｜`shop_price_pct`（购入价加价 %，取最大；先加价后吃 Voucher 折扣，卖价不吃）｜`interest_cap`（利息上限绝对覆盖，与 Voucher 取 min）｜`stickers`（{eternal|perishable|rental:{pct,rounds?}}，pct 取最大）。
- 求值（统一入口）：`_stake_ladder` 按 num 升序取阶梯 → `stake_sum` 加算 / `stake_blind_scale` 乘算 / 覆盖键后者生效 / pct 取最大；挂点 = `stake_blind_req`（new_session/_advance_blind/reroll_boss/静音键四处目标分）、`_payout`（blind_reward + interest_cap）、`effective_hands/hand_size/discards/joker_slots/_can_add_joker`（与牌组/Voucher 同一条加算链，D1 门票纪律不破）、`reroll_base_cost`、`discounted_cost`（加价）、new_session 起始金。
- 小丑贴纸（S1 全落地，数值照 wiki）：`_open_shop`/重掷定格 `shopStickers {jid:[stk..]}`（`_shop_stickers` 逐类掷 rand%100<pct，**Eternal/Perishable 互斥、Rental 可叠加**）；购买随卡进槽（slot `stk`，perishable 另带 `pr` 倒计时）。eternal = 卖出拒绝 + 自毁豁免（Black 30%）；rental = 买入钉 $1 + 关底每张 -$3（先扣租费再算利息，钱夹 ≥0）（Gold 30%）；perishable = 倒计时每关 -1、归零后 `_joker_perished` 在全部小丑评估点挡效果（仍占槽/可卖可毁/负片扩容照旧，wiki：debuff 只关效果）（Orange 30%，rounds=5）。
- 接口：`POST /api/rogue/new {deck?, stake?}`（未知 id → 400，缺省 white）；`POST /api/rogue/stakes → {stakes:[...]}`（公开只读，同 decks 口径）；state 增量 `stake`（当前档展开，旧会话兜底白档）+ jokers 展开的 `stk/pr`。
- UI：开局页「赌注难度」入口（复用牌组 pick/deckopt/deckbadge 同款类名与 `--dc` 色，零新增布局）→ 弹层八宫格；选中态持久化 `localStorage.gq-rogue-stake`；对局侧栏难度徽章 + 终局「赌注难度」行；贴纸角标（槽内 `rg2-jstk`、商店 `rg2-shopstk`、气泡 `rg2-tipstk`，易逝失效槽 `.rg2-jdead` 灰化）。
- 本地化偏离（数据文件 meta.deviations 同步）：① 无跨局解锁系统（同 Blank Voucher 口径），八档全部可选；② blind_scale 乘比 = Balatro 需求表逐档相除的分数（Ante2 800→900=9/8 … Ante8 50000→100000=2/1），Green×Purple 累积相乘逐位复现原表（A8 = 4 倍），Ante>8 沿用 Ante 8；③ 本站无尽层（ante≥4）同样吃加压。
- 验收：`tests/rogue_tests.py` S1 组 12 个测试函数（数据表八档/词表 + white 零漂移 + red 覆盖 + green/purple 乘比逐档黄金值 + black 永恒掷骰/卖拒/自毁豁免 + blue 弃牌与牌组互抵/The Water 压制 + orange 互斥/倒计时/mod 停摆/占槽可卖/rounds 参数 + gold 掷骰/钉价/逐张扣费/账序 + 开局流程路由/400/缺省 + 合成赌注证明「只改数据文件」可扩展 + 旧会话兼容 + 前端静态检查）；四门禁全绿（validate / rogue 1383 / scenario 141 / regress 204 零漂移）。

### PC 补充包完整化（2026-11-17 立项施工；§8.1 缺口 #4 落地）

- 目标：补充包做成完整可扩展框架——**后续新增/调整包类型、尺寸、内容池、掉率只改 `data/rogue_packs.json`，不改引擎/路由/前端逻辑**（同 V1/S1 纪律）。
- 数据：`data/rogue_packs.json` 的 `packs[]` = Balatro 全 15 包（5 类 × 3 尺寸，balatrowiki.org/w/Booster_Packs 2026-11-17 原表）。字段 `id/name/desc/cost/size/choose/kind/weight/family/icon/first_run/note`：cost $4/$6/$8；size 奥术/天界/标准 3/5/5、小丑/幻灵 2/4/4；choose Normal/Jumbo=1、Mega=2；weight = wiki 原表 4/2/0.5、1.2/0.6/0.15、0.6/0.3/0.07 ×100 整数化；kind 词表 `tarot|planet|spectral|joker|card`（词表外不上架——数据先行）；family 是 Voucher pack_mix/pack_planet_first 的匹配键（尺寸变体与基础版同族）；first_run=每局第一家商店包位 0 必出小丑包（wiki 原文）。
- 引擎（`rogue_core.py`「Pack 补充包」段）：会话增量 `pdefs`（开局定格快照，旧存档无 = 内建三包兜底 PACK_DEF_FALLBACK 均匀三选一零漂移）/ `shopPacks`（[{key,items}]，基础 2 位 + Voucher pack_slots 引擎位）/ `pendingPackKind`。挂点：`_open_shop` 每位独立抽包（weight × kind_weight 加权、first_run 规则、池不足该尺寸下架）、重掷不刷新（既有口径）、`shop_action("buy_pack", arg=包位下标)` 各位独立买入（同刻至多一个待选包）、`open_pack(idx)` 支持单下标/数组/skip、内容按 kind 落位（消耗品进槽 / 小丑经本局池排除已持有直接进槽不记 jokerSeen / 扑克牌经 `_give_extra_card` 记 extraCards 与隐生副本同管线）；Mega 没拿满（张数 < choose）也计一次 packsSkipped（wiki Red Card 口径）；pack_cost/pack_size/pack_slots 三个 Voucher 引擎位全部接通（32 张正式表无此需求，合成卡可测）。
- 路由：买包复用 `POST /api/rogue/shop {action:"buy_pack", arg:<包位下标>}`（无新动词）；开包 `POST /api/rogue/open_pack {token, arg}` arg=单下标（旧口径）或下标数组或 skip；新增 `POST /api/rogue/packs`（公开只读，同 decks/stakes 口径）。shop 增量 `packs` 数组（含 slot/name/kind/icon/cost/size/choose，未购前内容不下发）+ `pendingPackChoose`；`pack` 保留为第一个在售包位的旧形状镜像。旧会话由 `_sessions` 的 `_migrate_packs` 补 pdefs 快照 + 把 shopPackKind/shopPack 迁移成 shopPacks 单包位（正在逛的店不重生成）。
- UI：货架 2 包位循环渲染（`sh.packs`），尺寸徽章「N 张 · 选 M」+ 加大/超级边框分级；弹层选 1（点卡即选，旧口径）与选 2（点卡多选 + 「带走已选」确认，`aria-pressed` 同步）；内容三形态（消耗品 icon 卡 / 小丑贴图卡 / 扑克牌白卡面）；选数按槽位余量夹紧（消耗品/小丑分槽，标准包无槽位限制）。
- 本地化偏离（数据文件 meta.deviations 同步）：① 开包只在商店阶段（原版盲注中也可）；② 包内容互不重复（原版可能重复）；③ 包内小丑不做稀有度加权、不带版本/贴纸掷骰；④ Standard 包只出普通牌面（增强/版本/蜡封不在包内掷骰）；⑤ weight ×100 整数化。
- 验收：`tests/rogue_tests.py` PC 组 11 个测试函数（数据表 wiki 原值/快照/词表 + 多包位/独立买入/重掷不刷新/pack_slots 引擎位 + 选 1 选 2/少拿计跳包/槽位夹紧 + 标准包入牌组/重洗回归 + 小丑包池过滤/槽满拒绝 + first_run 首包规则 + Voucher/赌注挂点 + 旧会话兼容/迁移 + 路由/前端静态检查）；改造既有 t_pack/t_reroll_keeps_pack/t_pack_kinds/t_voucher_pack/t_voucher_merchant 五个测试到新形状（语义保持）。四门禁全绿（validate / rogue 1528 / scenario 141 / regress 204 零漂移）。

### C1 挑战牌组（2026-11-17 立项施工；§8.2 第二梯队「挑战牌组 20 套」框架落地）

- 目标：挑战做成独立可扩展的玩法入口——**后续新增/调整挑战只改 `data/rogue_challenges.json`，不改引擎/路由/前端逻辑**（同 V1/S1/PC 纪律）。没选挑战 = 全部挂点原样 = 零漂移。
- 数据：`data/rogue_challenges.json` 的 `challenges[]`（本批 4 个样例：cruelty / five_card_draw / blast_off 照 balatrowiki.org/w/Challenges 2026-11-17 原表可表达部分 + long_night 本站自创样例演示 force_boss/no_skip/ban_hand_types/depth 目标）。字段 `id/name/desc/icon/color/deck/stake/start/rules/goal/note`；引用的牌组/赌注/小丑/消耗品/信物/Boss id 必须真实存在，坏引用注入时静默忽略。
- 词表（引擎 `rogue_core.py`「Challenge 挑战牌组」实现段）：`deck`/`stake` 开局锁定（数据指定即覆盖玩家选择，无效回落 normal/white）｜`start.jokers=[{id,ed?,stk?,pr?}]`（贴纸固定生效不走赌注掷骰；槽容量走 `_can_add_joker` 同一口径夹紧）｜`start.consumables`（按 `effective_consumable_slots` 夹紧）｜`start.vouchers`（买了即持有语义，先于小丑注入）｜rules 加算 `hands/discards/hand_size/joker_slots/money_start/reroll_base`（与牌组/赌注/Voucher 同一条加算链，D1 门票纪律）｜`interest_cap` 绝对覆盖（与 Voucher/Stake 层层取 min）｜`blind_reward={small/big/boss}` 绝对覆盖（晚于 Stake 阶梯生效：挑战压过赌注）｜`ban_hand_types`（出牌入口拒绝 + `no_legal_play` 计入防死局无提示）｜`ban_jokers`（`joker_pool_ids` 单点过滤：商店/补充包/造卡/池剩余全生效）｜`ban_vouchers`（`_eligible_vouchers` 过滤）｜`force_boss`（`_pick_boss` 每个 Ante 固定同词条，Boss 重骰随之关闭）｜`no_skip/no_sell/no_reroll` 三开关｜`goal={type,n}`：clear3 打穿三章（缺省）/ depth 到达第 n 层 / hand_score 单手 ≥n 分——**纯派生**（读 cleared3/depth/maxHand 现值，不写会话字段）。词表外键归一化时丢弃（数据先行，补词表即亮）。
- 挂点：`new_session(chcfg=…, challenge=…)` 定格 `chDefs/challengeId` 快照 → 起始注入 `_ch_start_inject`（信物→小丑→消耗品，先于首关 effective_*，mod 修正随同一条链生效）→ `effective_hands/hand_size/discards/joker_slots/_can_add_joker/reroll_base_cost/interest_cap_of/_payout`（加算与覆盖）→ `play_hand`（禁牌型拒绝）→ `no_legal_play` → `joker_pool_ids/_eligible_vouchers/_pick_boss/can_reroll_boss/reroll_boss/can_skip/shop_action(sell/reroll)`。
- 接口：`POST /api/rogue/new {deck?,stake?,challenge?}`（未知挑战 400，缺省普通开局；挑战 deck/stake 覆盖玩家选择）；`POST /api/rogue/challenges`（公开只读，同 decks/stakes/packs 口径，按文件行序）。state 增量：`challenge`（选中挑战快照，无 = None）+ `chWon`（目标达成）。
- UI：开局页「挑战牌组」入口卡（复用 deckpick/deckopt/deckbadge 全套类名 + `--dc` 挑战色 + 图标方块）→ 弹层「不用挑战 + 挑战卡」（卡面带规则摘要/起始构筑/目标）；挑战自带 deck/stake 时对应入口卡禁用（title 说明「由挑战决定」）；对局侧栏挑战徽章 + 达成章（`rg2-chwon` mint）；终局战报加「挑战」行（达成后缀）。禁用牌型选牌即挡（rg2Blocked 读 state.challenge.rules）。
- 本地化偏离（数据文件 meta.deviations 同步）：① 挑战局积分/成就照常（原版挑战局不给解锁；本站单人积分不区分模式）；② 解锁链（打赢上一个解锁下一个）不做，全部直接可选（同 Stake 口径）；③ wiki 表里依赖未实现机制的挑战（Mad World 翻牌面 / Rich get Richer 筹码上限 / The Omelette Egg 卖价系 / Inflation 涨价等）暂不进表，机制落地后只补 JSON；④ 起始金统一走 rules.money_start 加算，不设覆盖键；⑤ blast_off 的 Burglar 未实现，禁令先挂账休眠（过滤零影响），补卡即生效。
- 验收：`tests/rogue_tests.py` C1 组 9 个测试函数（数据表四样例/词表/引用真实性 + 归一化坏行丢弃 + 起始注入/槽位夹紧/坏 id 忽略/起始金同链 + 规则挂点全家桶（禁牌型/死局提示/禁小丑/禁信物/强制 Boss/禁跳卖掷/奖励覆盖/利息 min/重掷加算/mod 同链）+ 与牌组/Voucher/Stake/补充包同源不冲突 + 目标三型纯派生 + 旧会话兼容 + 路由/门槛/覆盖/列表 + 前端静态检查）。四门禁全绿（validate / rogue 1672 / scenario 141 / regress 204 零漂移）。

### B8 Boss / Ante 终局结构（2026-11-17 立项施工；§8.1 缺口 #5 落地）

- 目标：Boss / Ante 结构补到 Balatro 完整口径——**后续新增或调整 Boss 只改 `data/rogue_bosses.json`，不改引擎逻辑**（同 V1/S1/PC/C1 纪律）。
- 数据：`data/rogue_bosses.json` 的 `bosses[]` 扩到 Balatro 全量 28 个（23 普通 + 5 终局，balatrowiki.org Boss_Blinds/Blinds 2026-11-17 原表）。字段在 `id/name/desc/effect/param` 外新增 `showdown`（终局标记）；param 增 `min_ante`（照 wiki：Ox=6/Serpent=5/Plant=4/Eye=Tooth=3/House 等=2）与 `reward`（终局 $8，wiki Showdown reward）。
- 主局结构（引擎 `rogue_core.py`）：**Ante 1~8 = 主局**（每章 3 关共 24 关，`_BASE_BLINDS` 扩成 8 章真实表 ×0.8）；**Ante 8 的 Boss 关打终局 Boss**；**无尽层 Ante 9 起**（endless = ante>8），之后每 8 个 Ante（16/24/32…）再出终局 Boss；终局位与普通位分池抽取（`_pick_boss` 按 `is_showdown_ante` 过滤 + 各自 exhaustion）。挑战 `force_boss` 不分池（已在 bossDefs 即生效——「每个 Ante 同词条」的数据承诺优先于终局结构）。
- 新 effect 词表（引擎全认得，普通 Boss 缺的机制补齐）：`hook`（每手随机弃 2 张）/ `ox`（打出关初定格的 mostPlayed → 钱包清零）/ `facedown` 家族（param.fd = first/chance+denom/face/after_play → House/Wheel/Mark/Fish，面朝下只藏牌面、照样能出照常计分）/ `pillar`（本 Ante 打过的牌全削，cid 粒度）/ `serpent`（出牌/弃牌后恒抽 3 张，手牌可超上限）/ `acorn`（终局：小丑全翻面朝下 + 洗牌序，效果照常）/ `leaf`（终局：全牌削弱直到本关卖 1 张小丑，shop sell 放宽到盲注阶段）/ `crimson`（终局：每手 seed 禁用 1 个随机小丑）/ `bell`（终局：强制选中 1 张手牌，出牌必带弃牌必带，离手重指）；花色削弱补齐 The Club ♣ / The Window ♦。终局奖励 $8 走 `blind_reward_of`（param.reward → Stake 阶梯 → 挑战 rules 三层覆盖）。
- state/路由增量：boss/bossNext 带 `showdown`（前端终局徽章）；hand 的 fd 卡只发 `{fd:true}`（藏点数/花色/角标/cid）、jokers 的 fd 槽只发 `{uid,fd}`（卖/移动按 uid，效果照常服务端触发）；bell 标记随手牌下发。无新路由。
- UI：fd 手牌/小丑渲染卡背（`rg2-cardback`/`rg2-jback`）；Cerulean Bell 强制牌自动并入选中集且不可取消（`rg2-bellmark` 角标）；Verdant Leaf 盲注中出「卖」钮（解除削弱的唯一操作）；终局 Boss 徽章「☠ 终局 Boss」+ 预告带「终局 ·」前缀；开局页/规则文案「三章」→「八章（Ante 8 终局 Boss）」；mock 曲线同步 8 章。
- 本地化偏离（数据文件 meta.deviations 同步）：① Ante 9+ 基数沿用本站 ×2.5/章（锚点 Ante 8），不抄原版 Ante 9+ 公式（原版 Ante 12 即 3 亿，远超本站算分天花板，破坏无尽可玩性与深度成就）；② The Pillar 按 cid 粒度（自然同面牌共享 cid，打过一张同面全削）；③ Crimson Heart 禁用只作用于每手的三段结算，关底 round_end 不受影响；④ The Ox 的 mostPlayed 关初定格、并列取 TYPE_KEYS 固定序；⑤ Amber Acorn 面朝下小丑关底翻回；⑥ 挑战 force_boss 在终局位也让强制词条生效。
- 旧会话兼容（`migrate_boss_ante`，rogue.py `_sessions` 每次载入调用）：旧 bossDefs 快照缺终局标记 → 用现行文件重定格（同 vdefs 兜底口径）；bossNext 撞上新终局位 → 清空重抽；ante/blindIndex 公式自洽无字段迁移；cleared3 与三章通关奖励的历史入账保持，新局在 Ante 8 Boss 击破时记主局通关（R14 的 +25 触发点由 endless 翻转自然迁移到 Ante 8→9）。
- 验收：`tests/rogue_tests.py` B8 组 15 个测试函数（八章全表黄金值 / 分池与 min_ante / hook·ox·house·wheel·fish·mark·window·club·pillar·serpent·acorn·leaf·vessel·crimson·bell 逐机制 / Ante 8 真实推进与重骰 / 无尽循环 8/16/24 / 与挑战·Stake·Voucher·商店·静音键·跳关不冲突 / 旧会话迁移 / 28 词条词表覆盖）+ 既有 endless/stake/R14/成就黄金值同批同步。四门禁全绿（validate / rogue 1833 / scenario 141 / regress 204 零漂移）+ G7 194/194。

### D2b 牌组 6→15（Balatro 全量；施工/测试组名 D2，2026-11-17）

- 目标：牌组全数据驱动——**后续新增/调整牌组只改 `data/rogue_decks.json`，不改引擎/路由**（同 V1/S1/PC/C1/B8 纪律）。
- 数据：`normal`（本站默认/旧会话兜底，Balatro 无此牌组）+ Balatro 1.0 全 15 套（红/蓝/黄/绿/黑/魔术/星云/幽灵/废弃/棋盘/黄道/彩绘/立体/等离子/混沌），共 16 行。数值照 balatrowiki.org Decks 页 2026-11-17 复核：绿=无利息、剩手 $2、剩弃牌 $1；魔术=水晶球 + 2 愚者；星云=望远镜、消耗品槽 -1；幽灵=幻灵进商店 + 起始幻灵；废弃=无人头牌（40 张）；棋盘=26♠+26♥；黄道=塔罗商人/星球商人/超额存货；立体=击败 Boss 得双倍标签；等离子=筹码倍率取平均 + 基础盲注目标 ×2；混沌=点数花色 seed 派生随机。
- 字段词表（引擎 `rogue_core.py`「牌组」段）：`param` 数值键 `hands/discards/hand_size/joker_slots/money_start/consumable_slots`；可选字段 `start_vouchers[id...]`（买了即持有语义）｜`start_consumables[id...]`（按消耗品槽夹紧）｜`start_tags[id...]`｜`boss_tag`（Boss 击破后获得标签）｜`build: abandoned|checkered|erratic`｜`no_interest` + `round_end_hand_money/round_end_discard_money`｜`plasma`｜`shop_spectral`｜`blind_scale`。坏引用静默忽略。
- 引擎挂点：`base_cards(sess)` 统一生成物理牌（普通/废弃沿用 r:s cid，棋盘/混沌用 bN cid 允许同面多张；混沌锚点 `rand(seed,'erratic',i,0|1)`，跨关稳定）→ `_new_deck`/`deck_total`/`ensure_card_ids` 全走它；起始物 `_deck_start_inject`（先于挑战注入，槽位同源夹紧）；`effective_consumable_slots` 加牌组修正；`stake_blind_req` 末尾乘 `blind_scale`；`_payout` 绿牌组分支；`score_play` 末尾等离子平均段（`kind:"deck", ref:"plasma"` 事件，先平均再乘 score_bp）；`_settle_blind` 的 `boss_tag`。
- 本地化偏离（数据文件 `meta.deviations` 同步）：① 幽灵起始幻灵已在 S2 切回 Hex（咒术），不再是印记；② 无跨局解锁，全部直接可选（同 Stake）；③ normal 为本站兜底；④ Plasma 的 X2 基础目标照 wiki，但无尽层仍用 ×2.5/章。
- 验收：`tests/rogue_tests.py` D2 组 6 个测试函数（数据表 16 行/字段引用 + 起始物四套/坏引用/无配置兼容 + 废弃 40 张/棋盘 26+26 与副本销毁/混沌 seed 稳定 + 绿牌组结账黄金值/普通零漂移 + 等离子 48→169 与目标 240→480 + 旧会话/未知 id/挑战覆盖/public_state/旧六套零漂移）。

### S2 幻灵 4→18（Balatro 全量，2026-11-17）

- 目标：幻灵全数据驱动——**后续新增/调整幻灵只改 `data/rogue_consumables.json`，不改引擎/路由/前端逻辑**（同 V1/S1/PC/C1/B8/D2/T2 纪律）。原 5 行（Immolate / Sigil / Cryptid / Black Hole + 本站静音键）语义零漂移。
- 数据：`spectrals[]` 扩到 **19 行** = Balatro 18 + mute。新增 Familiar / Grim / Incantation / Talisman / Aura / Wraith / Ouija / Ectoplasm / Ankh / Deja Vu / Hex / Trance / Medium / The Soul。Talisman / Deja Vu / Trance / Medium 在 Balatro 原版是幻灵，本站 22 张塔罗表早先已用四张同名本地卡（既有偏离）；为保塔罗零漂移，幻灵版 id 用 `sp_` 前缀（`sp_talisman/sp_deja_vu/sp_trance/sp_medium`），效果相同。
- 新 effect 词表（引擎 `rogue_core.py`「消耗品」段，全部服务端权威）：`random_enhanced`（销毁随机 N + 造随机增强牌，ranks=face/ace/numbered）｜`apply_edition`（选中牌随机版本 foil/holo/poly）｜`rank_random`（全手同点）｜`joker_negative`（随机小丑负片）｜`copy_joker_wipe`（Ankh：复制随机小丑去负片 + 销毁其余）｜`joker_edition_wipe`（Hex：随机小丑多彩 + 销毁其余）｜`create_joker`（Wraith 稀有 + 清零 / The Soul 传奇 + 必须空槽）。已有的 `apply_seal` 直接承载四张蜡封幻灵。
- 新字段：`weight`（Spectral 包内容池权重；The Soul/Black Hole 3 = 0.3%，其余幻灵 62，塔罗/星球缺省 1 与旧均匀抽取逐位一致）｜`requires.joker_rarity`（池依赖：当前无 `rarity=legendary` 小丑 → The Soul 休眠，不进商店/包/起始注入；补卡后自动点亮，引擎零改动）。`param.hand_size` 为通用永久手牌上限修正（Ouija/Ectoplasm -1，走 `handSizeMod` 与 `effective_hand_size` 同一条链）。
- 兼容：槽位夹紧/卖价公式（幻灵 $2）/`lastConsumable` 不记录幻灵/`tarotsUsed/planetsUsed` 不计数/补充包与商店权重/`pack_mix`/`ethereal` 标签全部沿用；旧会话缺 `handSizeMod`/`jokerRarities` = 0/空池，Ouija 仍可 -1、Soul 保持休眠。
- 本地化偏离（数据文件 `meta.deviations` 同步）：① 四张蜡封幻灵 `sp_` 前缀；② The Soul 休眠到补传奇小丑；③ 单张 $3 货架仍对幻灵等权（wiki 只给包内 0.3%）；④ 随机增强在 8 种增强里等概率；⑤ Ankh 保留版本/贴纸/growth 现值、只去负片；⑥ Aura 不加 Negative；⑦ Ankh/Hex 销毁小丑不给卖价，且 Eternal 小丑不被销毁（与 S1 贴纸语义一致）。
- 验收：`tests/rogue_tests.py` S2 组 8 个测试函数（全表/权重/requires + 三张增强造牌 + 四蜡封/Aura + Ouija/Ectoplasm 手牌上限 + Ankh/Hex 复制销毁 + Wraith/Soul 休眠与合成传奇点亮 + 池/卖价/lastConsumable/旧会话 + weight0 不进包）；四门禁与 G7 见批次末。

### C2 挑战 4→20（Balatro 全量，2026-11-17）

- 目标：挑战全数据驱动——**后续新增/调整挑战只改 `data/rogue_challenges.json`，不改引擎/路由/前端**（同 C1 纪律）。没选挑战 = 全部挂点原样 = 零漂移。
- 数据：`challenges[]` 扩到 **21 行** = wiki 20 个（The Omelette / 15 Minute City / Rich get Richer / On a Knife's Edge / X-ray Vision / Mad World / Luxury Tax / Non-Perishable / Medusa / Double or Nothing / Typecast / Inflation / Bram Poker / Fragile / Monolith / Blast Off / Five-Card Draw / Golden Needle / Cruelty / Jokerless）+ 本站 long_night，行序 = 文件行序 = 列表接口顺序。
- C2 新规则键（归一化 + 挂点全文见 `rogue_core.py`「Challenge 挑战牌组」段）：`no_hand_money`（剩手不出钱）｜`no_shop_jokers`（商店不卖小丑）｜`all_jokers_eternal`（新进槽小丑补永恒）｜`debuff_played`（打过的牌本手后永久削弱，cid 粒度跨关）｜`chips_cap_money`（乘倍率前筹码 ≤ 现金）｜`card_enh/card_seal/card_enh_face`（整副牌增强/蜡封/人头增强，`base_cards` 每次重建重贴）｜`hand_size_base/hand_size_money_div/hand_size_money_step`（Luxury Tax）｜`discard_cost`（Golden Needle 每次弃牌付费）｜`price_step`（Inflation 每次购买永久涨价，重掷不涨）｜`face_down_chance`（X-ray 1/4 抽牌面朝下）｜`joker_lock_ante`（Typecast 击败指定 Ante Boss 后锁 0 槽并补永恒）｜`ban_bosses/ban_tags/ban_packs/ban_consumables`（Boss 抽取/标签抽取/包上架/消耗品池单点过滤）。
- 数据映射（wiki 原表可表达部分全部落地，缺项写 note 不写坏引用）：Omelette 三无 + 禁 Seed Money/Money Tree/Golden Joker（5 Egg 未实现）；Rich $100 + 种子基金/摇钱树 + 筹码上限；X-ray 1/4 面朝下；Mad World 双起始小丑 + 无剩手钱/利息 + 禁 The Plant（32 张牌堆未实现）；Luxury 10 起手每 $5 -1；Non-Perishable 全永恒 + 禁自毁四张 + 禁 Verdant Leaf；Medusa 人头石头（大理石小丑未实现）；Double or Nothing 全红封 + 打过削弱；Typecast Ante4 锁槽 + 禁 Verdant Leaf；Inflation 涨价 + 禁清仓/清算（Credit Card 未实现）；Bram 商店无小丑 + 女皇塔罗 + 魔术戏法/幻觉（Vampire/Emperor 未实现）；Fragile 全玻璃 + 双 Oops + 禁 Standard 包/标签与改牌途径；Blast Off/Five-Card Draw/Golden Needle/Cruelty 照 wiki；Jokerless 0 槽 + 禁 Buffoon 包/造卡标签/相关 Boss/信物/幻灵；15 Minute City 双永恒起始（牌堆构成未实现）；On a Knife's Edge/Monolith 缺卡写 note。
- UI：开局页挑战弹层复用 `.rg2-deckgrid` + `.rg-modal-card` 内部滚动（`max-height:calc(100dvh-32px)`，21 行手机单列/桌面双列不横向溢出）；挑战摘要补 C2 新键（剩手无钱/商店无小丑/全永恒/打过削弱/筹码≤现金/起手 N/1/N 面朝下/弃牌 $N/每次购买 +$N/Ante N 后锁槽/全牌玻璃/红封/人头石头/各类 ban 计数）。
- 本地化偏离（数据文件 `meta.deviations` 同步）：① 挑战局积分/成就照常；② 无解锁链，全部直接可选；③ 起始金走 `money_start` 加算；④ 未实现卡/机制（Egg、Credit Card、Ceremonial Dagger/Pinned、Rocket、Burglar、Card Sharp、Turtle Bean、Marble Joker、Obelisk、Vampire、The Emperor、Judgement 等）写 note，补卡后只改 JSON；⑤ 15 Minute City/Mad World 牌堆构成未实现；⑥ Fragile 双 Oops 不叠乘概率（1/2 而非必碎）、Inflation 的「升级牌型」价不涨、Typecast 锁在结算时生效、Jokerless 0 槽同时挡负片；⑦ Rich 筹码上限在算分最后一步执行。
- 验收：`tests/rogue_tests.py` C2 组 7 个测试函数（21 行/引用真实性/词表覆盖 + 经济/手牌类 + 牌面类 + 小丑类 + 无规则降级 + 坏引用容错 + 前端静态检查）；四门禁全绿（validate / rogue 2389 / scenario 141 / regress 204 零漂移）+ G7 194/194。


### T2 标签 8→24（Balatro 全量，2026-11-17）

- 目标：标签全数据驱动——**后续新增/调整标签只改 `data/rogue_tags.json`，不改引擎/路由/前端**（同 D2 纪律）。原 8 个标签 effect/语义保持零漂移。
- 数据：24 个 = 原 8（投资/优惠券/杂耍/D6/轨道/经济/双倍/速度）+ 新 16（信物/Boss/标准/秘术/流星/小丑/熟手/废料/幻灵/补货/罕见/稀有/箔光/全息/多彩/负片）。字段新增 `min_ante`（wiki Ante2+ 的 9 个：Standard/Meteor/Buffoon/Handy/Garbage/Ethereal/Top-up/Negative；Orbital 为兼容 v1 保持 Ante1，记入文件 deviations）与 `weight`（默认 1，0=不进池）。
- effect 词表（引擎 `rogue_core.py`「标签」段）：`money_boss/shop_free/hand_size/reroll_free/hand_level/money_double/double_tag/money_speed`（原 8）+ `voucher_extra`（下一店额外一张 Voucher → `shopVoucher2`）｜`boss_free_reroll`（免费重骰 Boss，不占次数）｜`free_pack{kind,mega}`（下一店免费包位：card/tarot/planet/joker/spectral）｜`free_joker{rarity}`（下一店免费罕见/稀有）｜`free_edition{ed}`（下一店第一张基础小丑免费并附版本）｜`money_per_played{per}`（本局打出次数）｜`money_per_unused_discard{per}`（本局结算累计未用弃牌）｜`topup{n,rarity}`（立即造普通小丑）。
- 挂点：`tag_pool`/`draw_tag`（按 Ante 过滤 + 权重加权，锚点 `rand(seed,'tag',blindIndex,salt)`；旧等权池同分布）→ `gain_tag` 即时/延迟效果 → `_open_shop` 的 `_apply_tag_shop`（免费小丑/版本/包/第二信物）→ `_payout`/`_settle_blind`（绿牌组、Boss 标签、`unusedDiscards` 累计）。`shop_view` 增量 `voucher2`、按 `shopFreeIds` 下发 0 价小丑、免费包 `free:true`。
- 本地化偏离（数据文件 `meta.deviations` 同步）：① 优惠券仍是「本店小丑免费」不扩包/消耗品；② Top-up 走本局已拥有小丑池；③ 版本标签只作用于本店基础版本在售小丑；④ 立体牌组按 wiki 给双倍标签（任务简述写「负片标签」，以 wiki 为准）。
- 验收：`tests/rogue_tests.py` T2 组 6 个测试函数（24 表/Ante 门槛/权重 0 与 3/旧会话空池 + 免费包五类 $0 可买 + 罕见/稀有/四版本免费买入/负片扩容 + 第二信物购买/Boss 免费重骰不占次 + 熟手/废料/Top-up + 原 8 零漂移/立体双倍/双倍复制新标签/跨系统同场/public_state）。四门禁与 G7 见批次末。



### J1 商店/小丑池稀有度权重（2026-11-17 立项施工；§8.2「商店稀有度权重」落地）

- 目标：补到 150 张后不能再用池内等概率（84 张时 58/23/3 巧合接近 70/25/5，150 张会滥出 Rare）。权重**数据驱动**，后续调稀有度只改 `data/rogue_jokers.json` 的 `meta.rarityWeights`。
- 数据：`meta.rarityWeights = {"common":70,"uncommon":25,"rare":5,"legendary":0}`（balatrowiki.org Joker 稀有度口径；原版商店约 70/25/5，Legendary 只从 The Soul 出，随机池权重 0）。`meta.rarityWeightsNote` 存同一说明。每张小丑可选 `weight`（卡级权重，缺省 1；0 = 不参与随机抽取）。
- 引擎（`rogue_core.py`「J1 稀有度权重」段）：`rarity_weights(cfg)` 归一（缺省键沿用默认、负值夹 0）/ `_pick_joker_weighted(...)` 单点抽取，**两级**——先按稀有度档位权重掷档，再在该档内按卡级 `weight` 加权。全部 seed 派生（`rand(seed, label, shopNo, k, 0/1)`），不读系统随机；空池/参与权重全 0 返回 `""`（货架空位/不生成，不抛异常）。
- 挂点：商店 2 小丑位（`_shop_pair`，含重掷/Overstock 扩容）｜Buffoon 小丑包内容（`_pack_items` kind=joker）｜Riff-Raff / Top-up 造卡（`_give_random_joker`）｜免费小丑标签（`_apply_tag_shop`，Uncommon/Rare 指定稀有度走档内加权）｜The Soul 指定 `legendary` 生成（指定稀有度**不受**全局 0 限制）。
- 会话：`new_session(..., rcfg=…)` 定格 `sess.rarityW` 快照；旧会话无该字段 = 引擎默认（零迁移）。服务端 `rogue.py` 从 `_JCFG_META.rarityWeights` 传入。
- 稀有度修正：`rg_stuntman` 原标 Uncommon，按 wiki 修正为 **Rare**（84 张新分布 Common 58 / Uncommon 22 / Rare 4）。任务简报里的「缺 Uncommon 41 / Rare 17」是按旧标注算的；按 wiki 修正后是 **缺 Uncommon 42 / Rare 16**，总数仍 66。
- 漂移：种子局的商店/小丑包具体上架 id 会因权重变化而变（这是本批目的，不为保基线回退）；分布统计与种子稳定性见 `tests/rogue_tests.py` J1 组。现有黄金值与 `regress.py` 204 条接口断言均未依赖具体货架 id，故本批复跑零漂移、**未重存基线**；实测分布 Common 69.5% / Uncommon 25.6% / Rare 4.9%（8000 次货架）。

### J2 小丑缺失机制预埋（2026-11-17；为最后补 66 张做到「只加 JSON + 贴图」）

- 口径：对照 balatrowiki.org 150 张全表（2026-11-17 拉取），本仓库已实现 84 张；缺 66 张（Common 3 / Uncommon 42 / Rare 16 / Legendary 5）。预埋批不新增任何小丑数据行，只把机制词表与引擎挂点补齐，用 `tests/rogue_tests.py` J2 组的合成小丑验证。
- **数据落地（2026-11-17，已完成）**：`data/rogue_jokers.json` 追加 66 行，总数 **84 → 150**（61/64/20/5；`rg_<snake_name>` 唯一 id）。数值/效果逐字照 `balatrowiki.org` 145 张普通/罕见/稀有 + 官方 5 张传奇；5 张传奇走 `cost:20`、只从 The Soul 指定稀有度生成（全局权重仍 0）。`tests/rogue_tests.py` 的 J2 数据组锁 150 张、稀有度分布 61/64/20/5、贴纸唯一存在、66 张 id/EnglishName/note 对应，并挑 20+ 张有代表性的卡做真实数据行效果断言。
- 贴纸分配口径：旧闲置池 20 张中启用 19 张（`15,31,47,49,70,72,73,76,84,86,88,89,90,98,99,100,102,103,105`）+ 卡池4 新入库 `106..152` 全部 47 张，共 66 张；**每张只用一次，留旧闲置 `01` 未用**。传奇 5 张用 SSR（111/119/121/129/130），Rare 16 张用 SSR（47/49/70/72/73/76/88/103/112/122/125/128/136/137/140/143），Uncommon 42 张用 SR 14 + R 16 + N 12，Common 3 张用 N；分配表见 `tests/rogue_tests.py` 的 `NEW_J2` 与数据行 `sticker`。
- 落地时的两处口径修正：① Loyalty Card 按 wiki「每 6 手 ×4」写 `xmult_cycle.every:6`（上表备注的「每 5 手」是预埋期笔误）；② Hit the Road 的 `discardedJacks` 在 `_blind_start_apply` 重置，落实 wiki「this round」语义（仅影响该卡；旧 84 张不读此计数）。Turtle Bean 只写 `mod_decay:{start:5,per_round:-1}`，不重复写 `mod.hand_size`（引擎两处加算会重复）。另：Jokerless 等 0 小丑槽挑战下 The Soul 的 `requires.joker_rarity` 不点亮（`_cons_available` 先判槽位）。
- 新 effect 词表（全部可选字段，旧 84 张不写 = 零影响；`rogue_core.py`「J2 机制预埋」段）：
  - 计分乘区：`xmult_if`（`final_hand`/`hand_type_repeated`/`enhanced_deck_ge:N`/`boss_blind`）｜`xmult_empty:{base,per}`｜`xmult_per_rarity:{rarity,xmult}`｜`xmult_target:{kind:"suit"|"card",xmult}`（目标每关 seed 轮换）｜`xmult_cycle:{every,xmult}`｜`xmult_decay:{base,step}`｜`per_blind_xmult:n`｜`sell_sum_mult:true`
  - 成长/触发：`growth.on` 增 `card_scored`；`xgrowth.on` 增 `enhanced_scored/cards_added/discarded_jacks/destroyed_faces/discards/obelisk/steel_cards/stone_cards/enhanced_cards/blinds_skipped`（可带 `div`）；`strip_enh`｜`convert_played:{cond,enh}`｜`card_growth:{chips,mult,cond}`（写 `cardMods.chip/mult`）｜`retrigger.on` 增 `final_hand/all_scored` + `retrigger.expire_hands`｜`play_once:{once_per_blind,single,rank,destroy,copy_card,make}`｜`chance.xmult`｜`make:"spectral"`（hand_contains/chance）
  - 盲注/关底/弃牌/sell：`blind_start:{mod:{hands,discards},discards_zero,add_card:{random,r,s,enh,seal,count,ed},destroy_right,destroy_random}`｜`growth.on:"neighbor_sell"`｜`round_end_make:{cond:"money_le:N",kind:"tarot"|"spectral"}`｜`round_end_money`｜`boss_kill_money`｜`jokers_sell_value`｜`mod_decay:{hand_size,start,per_round}`｜`discard_hook:{once_per_blind,single,destroy,money,upgrade_hand_type}`｜`on_sell:"boss_mute"|"double_tag"|{kind:"duplicate_joker",rounds:n}`｜`shop_exit_negative:true`
  - 经济/全局：`debt_limit:n`（Credit Card，负钱买入）｜`free_planets:true`｜`allow_dupes:true`｜`boss_mute:true`｜`copy:1|-1`（Blueprint/Brainstorm：解引用右/左邻；计分三段 + 关底 + 全局 flag）
- 66 卡映射（稀有度 / 所需机制 / 引擎状态）。**状态 = 本批已完成，补卡时只需加 JSON 数据行与贴图**，除非备注另有说明：

| # | 卡 | 稀有度 | 所需机制 | 状态 | 备注 |
|---|---|---|---|---|---|
| 1 | Credit Card | Common | `debt_limit` | ✅ 本批 | 买入可到 -$20；卖/租借仍按原账 |
| 2 | Egg | Common | `growth.on:round_end op:sell_value`（实例 `sv`） | ✅ 本批 | 卖价走 `sell_value_for(…, jk)` |
| 3 | Swashbuckler | Common | `sell_sum_mult` | ✅ 本批 | 其他小丑卖价（含 `sv`）加进倍率 |
| 4 | Joker Stencil | Uncommon | `xmult_empty` | ✅ 本批 | 空槽+自身 = `base+per×empty` |
| 5 | Ceremonial Dagger | Uncommon | `blind_start.destroy_right` + `growth.neighbor_sell` | ✅ 本批 | 销毁右邻，永久 +2×卖价倍率 |
| 6 | Marble Joker | Uncommon | `blind_start.add_card`（enh=stone） | ✅ 本批 | 进 extraCards + 当前牌堆 |
| 7 | Loyalty Card | Uncommon | `xmult_cycle` | ✅ 本批 | 每 5 手 ×4（全局出牌计数） |
| 8 | Dusk | Uncommon | `retrigger.on:final_hand` | ✅ 本批 | 本关最后一手全牌复跑 |
| 9 | Fibonacci | Uncommon | `card_scored` + `cond:rank_any:14,2,3,5,8` | ✅ 现有词表 | 纯数据 |
| 10 | Steel Joker | Uncommon | `xgrowth.on:steel_cards`（bp 20） | ✅ 本批 | 全牌组钢铁牌计数 |
| 11 | Burglar | Uncommon | `blind_start.mod` + `discards_zero` | ✅ 本批 | +3 手、弃牌清零 |
| 12 | Sixth Sense | Uncommon | `play_once`（single/rank6/destroy/make spectral） | ✅ 本批 | 首手单张 6 |
| 13 | Hiker | Uncommon | `card_growth:{chips:5,cond}` | ✅ 本批 | 永久写 `cardMods.chip`，计分读取 |
| 14 | Card Sharp | Uncommon | `xmult_if:hand_type_repeated` | ✅ 本批 | 本关同牌型已打过 |
| 15 | Madness | Uncommon | `blind_start.destroy_random` + `per_blind_xmult` | ✅ 本批 | 每次选盲注 +0.5 并毁随机小丑 |
| 16 | Séance | Uncommon | `hand_contains` + `make:spectral` | ✅ 本批 | 同花顺造幻灵 |
| 17 | Vampire | Uncommon | `xgrowth.on:enhanced_scored` + `strip_enh` | ✅ 本批 | 每张增强牌计分 +0.1 并剥增强 |
| 18 | Hologram | Uncommon | `xgrowth.on:cards_added` | ✅ 本批 | 读 `extraCards` 张数（隐生/新增牌） |
| 19 | Rocket | Uncommon | `round_end_money` + `boss_kill_money` | ✅ 本批 | 每关 +$1，Boss 击破 +$2 |
| 20 | Midas Mask | Uncommon | `convert_played:{cond:face,enh:gold}` | ✅ 本批 | 计分人头牌永久变金 |
| 21 | Luchador | Uncommon | `on_sell:"boss_mute"` | ✅ 本批 | 卖出即禁本关 Boss（可重算目标分） |
| 22 | Gift Card | Uncommon | `jokers_sell_value` | ✅ 本批 | 关底其他小丑 `sv` +$1 |
| 23 | Turtle Bean | Uncommon | `mod_decay:{hand_size,start,per_round}` | ✅ 本批 | 实例 `md` 每关 -1，夹 ≥0 |
| 24 | To the Moon | Uncommon | `extra_interest` | ✅ 本批 | 每 $5 多一份利息（仍受利息上限） |
| 25 | Stone Joker | Uncommon | `trigger:scaler,key:stone_cards` | ✅ 本批 | 每张石头 +25 筹码 |
| 26 | Bull | Uncommon | `trigger:scaler,key:money` | ✅ 现有词表 | 纯数据（每 $1 +2 筹码） |
| 27 | Diet Cola | Uncommon | `on_sell:"double_tag"` | ✅ 本批 | 卖出获得双倍标签 |
| 28 | Trading Card | Uncommon | `discard_hook`（single/destroy/money） | ✅ 本批 | 首次单弃销毁 +$3 |
| 29 | Spare Trousers | Uncommon | `growth.on:hand_contains cond:two_pair` | ✅ 现有词表 | 纯数据 |
| 30 | Ramen | Uncommon | `xmult_decay:{base:2,step:.01}` | ✅ 本批 | 本关每弃一次 -0.01 |
| 31 | Seltzer | Uncommon | `retrigger.on:all_scored` + `expire_hands` | ✅ 本批 | 10 手后停摆（实例 `rh`） |
| 32 | Castle | Uncommon | `growth.on:discard cond:suit_target` | ✅ 本批 | 目标花色由 `_target_suit` 每关轮换 |
| 33 | Mr. Bones | Uncommon | `death_save` | ✅ 本批 | 分数 ≥25% 目标时消耗自身保命过关 |
| 34 | Acrobat | Uncommon | `xmult_if:final_hand` | ✅ 本批 | 最后一手 ×3 |
| 35 | Sock and Buskin | Uncommon | `retrigger.on:card_match cond:face` | ✅ 现有词表 | 纯数据 |
| 36 | Certificate | Uncommon | `blind_start.add_card`（random/seal） | ✅ 本批 | 随机牌 + 随机蜡封 |
| 37 | Throwback | Uncommon | `xgrowth.on:blinds_skipped` | ✅ 本批 | 读本局 `skipCount` |
| 38 | Rough Gem | Uncommon | `chance:{denom:1,money:1,cond:suit:3}` | ✅ 现有词表 | 纯数据（♦ 计分 +$1） |
| 39 | Bloodstone | Uncommon | `chance.xmult` | ✅ 本批 | ♥ 计分 1/2 命中 ×1.5 |
| 40 | Arrowhead | Uncommon | `card_scored cond:suit:0 ops:chips50` | ✅ 现有词表 | 纯数据 |
| 41 | Onyx Agate | Uncommon | `card_scored cond:suit:2 ops:mult7` | ✅ 现有词表 | 纯数据 |
| 42 | Showman | Uncommon | `allow_dupes` | ✅ 本批 | 关闭本局无放回 + 允许已持有重复上架 |
| 43 | The Idol | Uncommon | `xmult_target:{kind:card,xmult:2}` | ✅ 本批 | 目标 rank+suit 每关轮换 |
| 44 | Satellite | Uncommon | `round_end per:planets_used` | ✅ 本批 | 每用一张星球 +$1 |
| 45 | Astronomer | Uncommon | `free_planets` | ✅ 本批 | 星球卡/天界包价格 0 |
| 46 | DNA | Rare | `play_once`（single/copy_card） | ✅ 本批 | 首手单牌复制进牌组 |
| 47 | Vagabond | Rare | `round_end_make:{cond:money_le:4}` | ✅ 本批 | 关底钱 ≤$4 造塔罗 |
| 48 | Obelisk | Rare | `obelisk` + `xgrowth.on:obelisk` | ✅ 本批 | 连续未打最常牌型累计；打到清零 |
| 49 | Baseball Card | Rare | `xmult_per_rarity` | ✅ 本批 | 每个 Uncommon ×1.5 |
| 50 | Ancient Joker | Rare | `xmult_target:{kind:suit}` | ✅ 本批 | 目标花色每关轮换 |
| 51 | Blueprint | Rare | `copy:1` | ✅ 本批 | 复制右邻；计分/held/关底/全局 flag（经济类 sell/shop 挂点不复制，补卡时按需扩） |
| 52 | Wee Joker | Rare | `growth.on:card_scored cond:rank:2` | ✅ 本批 | 每张 2 计分 +8 筹码 |
| 53 | Hit the Road | Rare | `xgrowth.on:discarded_jacks` | ✅ 本批 | 每张弃掉的 J +0.5 |
| 54 | The Duo | Rare | `hand_contains cond:pair ops:xmult2` | ✅ 现有词表 | 纯数据 |
| 55 | The Trio | Rare | `hand_contains cond:trips ops:xmult3` | ✅ 现有词表 | 纯数据 |
| 56 | The Family | Rare | `hand_contains cond:quads ops:xmult4` | ✅ 现有词表 | 纯数据 |
| 57 | The Order | Rare | `hand_contains cond:straight ops:xmult3` | ✅ 现有词表 | 纯数据 |
| 58 | Invisible Joker | Rare | `on_sell:{duplicate_joker,rounds:2}` | ✅ 本批 | 熬满 2 关卖出复制随机小丑（含成长/版本/贴纸） |
| 59 | Brainstorm | Rare | `copy:-1` | ✅ 本批 | 复制左邻（同 Blueprint 边界） |
| 60 | Driver's License | Rare | `xmult_if:enhanced_deck_ge:16` | ✅ 本批 | 全牌组增强牌 ≥16 ×3 |
| 61 | Burnt Joker | Rare | `discard_hook.upgrade_hand_type` | ✅ 本批 | 首次弃牌升级被弃牌型 |
| 62 | Canio | Legendary | `xgrowth.on:destroyed_faces` | ✅ 本批 | 每销毁一张人头 +1（`_remove_card_forever` 计数） |
| 63 | Triboulet | Legendary | `card_scored cond:rank_any:13,12 ops:xmult2` | ✅ 现有词表 | 纯数据 |
| 64 | Yorick | Legendary | `xgrowth.on:discards div:23` | ✅ 本批 | 每 23 张弃牌 +1 |
| 65 | Chicot | Legendary | `boss_mute` | ✅ 本批 | 常驻禁用 Boss 词条（卖出/离场后重算） |
| 66 | Perkeo | Legendary | `shop_exit_negative` | ✅ 本批 | 离店复制一张随机消耗品为负片 |

- 覆盖率：**66/66 已支持**（其中 12 张纯现有词表即可上数据；54 张依赖本批新增机制）。无「仍需机制」的卡。
- 已知边界/偏离（补卡时按此写 desc/验收）：
  1. Blueprint/Brainstorm 的 `copy` 覆盖计分三段、关底与全局 flag；不复制 `on_sell`/`shop_exit`/`extra_interest`/卖价类经济挂点（原版可复制，属极端组合；补卡时若需要再扩）。
  2. Perkeo 的负片消耗品仍占消耗品槽（原版 Negative 不占槽；槽满跳过），标 `neg:true` 供 UI 区分。
  3. Obelisk 的「最常打牌型」读关初定格 `mostPlayed`（与 The Ox 同源），不在本关内实时重算。
  4. Castle 的目标花色与 Ancient/Idol 一样走 `_target_suit/_target_card`（seed+blindIndex）；Castle 成长按弃牌动作累计。
  5. Madness 的 `per_blind_xmult` 从第一次选盲注起就 +0.5（原版从持有后起算；本站口径记录于此）；**J2 落地时按 wiki 收紧为仅小/大盲触发**：Boss 关不叠 `bx`、不销毁随机小丑（`_blind_start_apply` 的 `not_boss` 门）。
  6. Chicot 在盲注中途卖出时，本关 `bossMuted` 会按剩余 Chicot 重算（无则恢复词条与目标分）。
  7. Seltzer 的 `expire_hands` 只对自身复跑来源计数；被 Blueprint 复制时复制者不消耗目标次数（避免双扣）。
  8. `debt_limit` 只放开购买；租借扣费仍夹 0（原版可负，本站保持钱夹 ≥0）。


### P10 补卡批（2026-11-15 用户拍板：早期「不要加太多小丑、给后续表情包留内容」的节奏约束**作废**）

理由：P7 已补齐塔罗/星球/幻灵/增强/蜡封/补充包等机制，v1 排除的 10 张 Common 里 6~7 张现在可实现；Uncommon/Rare 也可批量补。当前 68 张小丑 / 104 贴纸，36 张闲置（P10a/P10b 两批落地后 **84 张小丑**，闲置 20 张）。
- **P10a**：8 Ball / Superposition / Hallucination（计分触发造塔罗）/ Red Card（跳过补充包 +3 倍率）/ Golden Ticket（金增强计分 +$4）/ Riff-Raff（选盲注造 2 张 Common 小丑）/ Fortune Teller（每用一张塔罗 +1 倍率）/ Cartomancer（选盲注造塔罗）= 8 张。
- **P10b**：Blackboard（手中全 ♠/♣ ×3）/ Hack（重触发 2/3/4/5）/ Oops! All 6s（概率翻倍）/ Pareidolia（所有牌视为人头）/ Space Joker（1/4 概率升级牌型）/ Troubadour（手牌 +2、出牌 -1）/ Seeing Double（含 ♣ ×2）/ Constellation（每用一张星球 ×0.1）= 8 张。
- 仍不可做：Egg / Swashbuckler（卖价系统）、Credit Card（负债系统）。

**痛点对应**：变数不多 → 标签（每关新决策）+ 消耗品（局内资源）+ Boss 词条（每章随机压制）三个新随机源；对子垄断 → Eye/Mouth/Psychic 词条定向反制 + 星球卡给追其他牌型的理由；跳关奖励 → P7-1。

**流程**：与 P6 同——主 agent 只发任务/校验/验证，子 agent 施工；每批 sim 复跑收敛（用户拍板要求）+ G7 对拍扩展；开工前置条件 = HY4 美化合入 + 算分审计报告消化完。

### P12 大数预测 UI（2026-11-17 用户提出：百亿/千亿/百万亿数不过来）

- 选牌后计分区新增「预计本手」：大数分段（万/亿/万亿/京/垓/秭）+ 科学计数（`≈1.25×10^15`），精确值放 `title`；`rgBig` 扩展千亿以上单位。
- 新增虚拟进度条：按「当前回合分 + 本手预计」/ 目标分 计算；未达线显示百分比，达线/超线显示「结算后超目标 N 倍」，超过目标时切薄荷绿；`prefers-reduced-motion` 关闭增长动画。
- 舞台预览 chip 同步用 `rgBig` 显示，不再露原始长数字；数字口径仍完全来自 `rgPreview` 本地确定性结果（chance/random 不计，服务端权威结算不变）。
- 只动 `js/rogue.js` + `index.html` 样式；无接口/状态变化。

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

## 8. 完整版差距盘点（2026-11-15 用户要求记录；**未立项、未排期，不是施工承诺**）

> 口径：下面“当前”是本仓库 2026-11-15 的实际数据快照（`data/rogue_*.json` + 引擎能力），“原版完整”是 Balatro 1.0 正式版。**记录不等于拍板**；真要开工，先按 §0 重新冻结范围，再按 §2 质量门施工。
>
> **2026-11-17 更新**：本表已按当日落地回填——幻灵 19（18+静音键，S2）、挑战 21（20+long_night，C2）、牌组 16 行（normal+15，D2）、标签 24（T2）、Boss 28（B8）、Voucher 32（V1）、Stake 8（S1）、补充包 15（PC）、小丑 150（J2）。**非小丑内容已全部齐平 Balatro**；剩余只有后续内容维护。

| 模块 | 当前 | 原版完整 | 差距 / 备注 |
|---|---|---|---|
| 小丑 | **150**（Common 61 / Uncommon 64 / Rare 20 / Legendary 5；J2 落地 2026-11-17） | **150**（61 / 64 / 20 / 5） | ✅ 齐。J2 预埋机制全部接线，66 行数据 + 卡池4 贴纸已入库；Legendary 只从 The Soul 幻灵出（全局权重 0） |
| 塔罗 | 22 | 22 | ✅ 齐 |
| 星球 | 9 | 9 | ✅ 齐 |
| 幻灵 | **19**（Balatro 18 + 本站静音键；S2，2026-11-17） | **18** | ✅ 齐（多一张本地化静音键） |
| 增强 / 版本 / 蜡封 | 8 / 4 / 4 | 8 / 4 / 4 | ✅ 齐 |
| Boss 盲注 | **28**（23 普通 + 5 终局；B8） | **28**（23 普通 + 5 终局） | ✅ 齐；Ante 8 终局结构已落地 |
| 标签 | **24**（T2） | **24** | ✅ 齐 |
| 牌组 | **16 行**（normal + Balatro 15 套；D2） | **15** | ✅ 齐（normal 为本站兜底） |
| Voucher | **32**（16 对基础+升级；V1） | **32**（16 对基础+升级） | ✅ 齐；商店 Voucher 位/永久效果/升级已落地 |
| Stake 难度 | **8**（White..Gold 累积式；S1） | **8** | ✅ 齐；Eternal/Rental/Perishable 贴纸已落地 |
| 挑战牌组 | **21 行**（wiki 20 + 本站 long_night；C1/C2） | **20** | ✅ 齐（多一张本站样例） |
| 补充包 | **15 包** = 5 类 × 3 尺寸（PC） | **5 类 × 3 尺寸**（Normal/Jumbo/Mega，1~2 选） | ✅ 齐；Standard/Buffoon、尺寸、Mega 2 选、第二包位均已落地 |
| 商店 | 2 小丑 + 1 消耗品 + 2 补充包 + 1 Voucher（Voucher 标签可加第二张） | 2 商品 + 2 补充包 + 1 Voucher | ✅ 齐 |
| 主局结构 | Ante 1~8 主局，Ante 8 终局 Boss，之后每 8 Ante 循环（B8） | 8 个 Ante，Ante 8 终局 Boss，之后每 8 Ante 循环 | ✅ 齐 |

### 8.1 影响最大的五个缺口

1. **Voucher 系统（最高优先）**：32 张 Voucher 负责小丑槽/消耗品槽 +1、手牌上限、利息、重掷、商店扩容、包尺寸等长期成长。它同时是 Magic/Nebula/Zodiac 等牌组和一批标签的前置，先做这个收益最大。
2. ~~**小丑内容量 84 → 150**~~ **已补齐（J2 落地，2026-11-17）**：66 张缺卡（42 Uncommon、16 Rare、5 Legendary）全部落库，机制按 J2 词表接线；素材用旧闲置 19 张 + 卡池4 新入库 47 张，**共 151 张贴纸，其中 150 张已配小丑（留旧闲置 01 未用）**。落地口径/偏离见 J2 段。
3. **Stake + 小丑贴纸**：8 档难度决定长线重玩；Eternal（不能卖/毁）、Rental（每回合扣钱）、Perishable（几回合后失效）都要先有难度/贴纸系统。
4. **补充包完整化**：Standard/Buffoon 包、Jumbo/Mega 尺寸、Mega 2 选、第二个包位；直接决定中后期 build 成型速度。
5. **终局结构与 Boss 内容**：补 15 个 Boss（含 5 终局）、Ante 8 结构、终局 Boss 池；只补 15 条数据不够，还要改 `blind_req`/主局推进。

### 8.2 第二梯队

- **标签 8 → 24**：多数可数据驱动，少数依赖 Voucher/包尺寸。
- **牌组 6 → 15**：Abandoned/Checkered/Erratic 要改牌堆构成，Plasma 要改算分，其余依赖 Voucher。
- **挑战牌组 20 套**：需要独立的 challenge 配置/入口系统。
- **商店稀有度权重**：~~现在 `_shop_pair` 是池内等概率~~ **已落地（J1，2026-11-17）**：`meta.rarityWeights` 70/25/5/0 两级抽取，覆盖商店/小丑包/造卡/免费标签；见 J1。
- **种子局/局内统计/150 张收藏页**：体验层长尾，不影响核心循环。

### 8.2.1 道具 / 遗物层（2026-11-17 用户提出，未立项、未排期）

> 用户想法：后续做「携带指定小丑卡进入游戏」「本局内商店刷新会一起刷新卡包」这类道具。记录结论：**框架支持，但需要新增统一的道具/遗物层**，不是在现有 JSON 里加两条效果就行。

**可复用的现有底座**

- 数据驱动 effect 词表：Voucher / Stake / Tag / Deck / Pack / Challenge 同一套模式；
- `new_session` 已有挑战 `start.jokers` 注入（指定小丑进局可直接复用）；
- 商店补充包已有 `shopPacks` / `_shop_pack_slots` 生成函数；
- 会话快照、旧档兼容、`regress` 基线、`COPY_FILES` 机制齐全。

**待拍板（开工前必须定）**

1. 获取方式：只做「开局携带」/ 商店道具位 / 账号仓库解锁（工作量与风险依次升高）。
2. 「指定小丑进局」：是否限「已拥有贴纸 ∩ 小丑池」、是否允许版本/贴纸、占不占槽。
3. 「reroll 刷新卡包」：只刷未售出的包位还是售出也补、每店限一次还是每次重掷都刷、是否加价。当前 `shop_action("reroll")` **刻意不刷新包**（Balatro 同款，防无限买包），道具就是显式开这个口子。

**建议 MVP（先做开局携带 + 未售出包位刷新）**

- 新数据 `data/rogue_items.json`：`{id,name,desc,icon,rarity,cost,effect,param}`；
  - `start_joker`：`param={id,ed?,stk?}`，开局注入（复用挑战起始小丑链）；
  - `shop_reroll_packs`：布尔被动，`shop_action("reroll")` 里 `item_flag` 命中时重生成未售出包位。
- `POST /api/rogue/new {items:[...]}` 校验未知/超槽/未拥有；`state.items` 下发；
- 开局页「道具」入口（复用牌组/挑战弹层样式），局内左栏道具面板；
- 旧会话无 `items` = 全部效果关闭，零漂移；新数据文件登记 `docs/INDEX.md` + `regress.py COPY_FILES`；
- 测试：指定小丑进槽/槽满、reroll 补包边界（不无限刷）、无道具零漂移、旧会话兼容、前端静态检查。

**风险**

- 开局直接带 Triboulet 等强卡会破坏前期曲线/成就线；建议首版限 Common/Uncommon 或只能带「已拥有池」。
- 刷新包是经济口子；必须限「只补未售出」或「每店一次」，否则会变成无限幻灵/小丑包。

状态：**仅记录想法，未开工、未排期**；等用户拍板获取方式与限制后按 V1/S1/PC 那种独立批次施工。

### 8.2.2 危机合约（CC，2026-11-17 用户提出，未立项、未排期）

> 灵感：明日方舟「危机合约」。用户拍板方向：**可以选多个 debuff，按强度获得「合约点」，再用合约点选正面 buff**；debuff 与 buff 不是固定配对，选择权交给玩家。

- 定位：开局前独立配置层，不消耗库存、不影响赌注本身；和 Stake（纯难度）、Challenge（固定规则+目标）、Item（积分/掉落消耗品）并列。
- 数据：建议 `data/rogue_cc.json`，`debuffs[]` + `buffs[]`，字段 `id/name/desc/kind/points/effect/param/category`；效果全部走现有词表（`blind_reward/money_start/mod/shop_price_pct/blind_scale/reroll_base/interest_cap` 等），不碰计分核心。
- 点数经济：debuff 给固定合约点，buff 花固定合约点；总点数不能透支；剩余点数不返还、不换钱，只展示为风险等级。**同轴 buff 价格必须高于 debuff 收益**（例：-1 弃牌给 2 点，+1 弃牌花 3 点），防止左右手互倒套利。
- 首批 debuff：小盲无奖励 +1 / 开局 $0 +1 / 每关 -1 弃牌 +2 / 手牌上限 -2 +2 / 商店加价 +20% +2 / Boss 目标 +15% +3 / 每关 -1 出牌 +4 / 小丑槽 -1 +4。
- 首批 buff：开局 +$5 花 2 / 首次重掷免费 花 1 / 每关 +1 弃牌 花 3 / 手牌 +1 花 3 / 利息上限 +2 花 2 / 随机 Common 小丑 花 3 / 小丑槽 +1 花 4。
- 限制（建议首版）：一局最多 3 条 debuff、2 条 buff；同 category 最多 1 条；未知 id/超支/同轴非法组合 400；合约局在战报/排行榜标记「合约 Lv.X」；**1e14/1e20/1e24 等纯净成就只认无合约局**。
- 技术：`new_session(..., cc=...)` 定格 `ccDefs/ccDebuffs/ccBuffs/ccRisk`；新增 `cc_sum(sess,key)` 与牌组/赌注/挑战/Voucher 同一条加算链；`POST /api/rogue/cc` 列表；`POST /api/rogue/new {cc:{debuffs,buffs}}`；前端开局页两列选择 + 点数预算条 + 局内徽章/终局风险行；旧会话无 `cc` = 零漂移。预计 2–3 天。

**配套「难度奖励层」设计（✅ 已随 RW1 落地，见 §8.2.5；下面留当时设计稿存档）**

- 用户指出：赌注/挑战没有 meta 回报就没有选择动机；奖励不要塞进各系统，加独立一层。
- 三层：局内奖励（CC 的 buff 本身就是奖励）/ 首通奖励（积分+道具）/ 声望奖励（成就、铭牌、独立榜）。
- 首通建议：白/红 +20/+30、绿/黑 +50/+70、蓝/紫 +90/+120、橙/金 +160/+220；挑战按 A/B/C 档 +60/+100/+150；合约风险 Lv3/Lv5 +80/+200；重复通关只给基础积分，不再给首通。
- 防刷：首通按「stake+challenge+cc风险」组合只领一次；弃局/失败不结算；高风险只提高稀有道具权重，不保证掉落；纯净榜与合约/挑战/赌注榜分开。
- 顺序建议：先 CC → 再道具库存/掉落 → 最后难度奖励层。

状态：**仅记录设计，未开工、未排期**；等用户拍板点数经济与限制后按独立批次施工。

### 8.2.3 危机合约（CC）落地（CC1，2026-11-17 开工，§8.2.2 拍板设计全量实现）

> 实现范围 = §8.2.2 的首批 debuff/buff 全表 + 点数经济 + 交互规则；「配套难度奖励层」仍留后续批次。改动文件：`data/rogue_cc.json`（新）、`rogue_core.py`（「危机合约 CC」段）、`rogue.py`（路由/校验/state）、`js/rogue.js` + `index.html`（入口卡/弹层/徽章/终局行）、`tests/rogue_tests.py`（CC 组 19 个测试）、`regress.py`（flows + API_PATHS 补 `/api/rogue/cc`，基线重存）。

**数据（data/rogue_cc.json，20 条）**

- debuffs 11 行（任务拍板表逐条）：小盲无奖励 +1（blind_reward small=0）/ 手头紧 +1（money_start -4，开局 $0）/ 少一次弃牌 +2 / 牌少两张 +2 / 商店加价 +2（购入价 +20%）/ Boss 加压 +3（Boss 目标分 +15%）/ 少一次出牌 +4 / 尺寸紧凑 +4（小丑槽 -1）/ 偏科税 +3（非专精牌型 ×0.9，`param.requires_buff=cc_specialty`）/ 对子税 +2（pair/two_pair ×0.85）/ 同花税 +2（flush/straight_flush ×0.85）。
- buffs 9 行：免费重掷 1（本局第一次商店重掷免费，不推高价；**CC3 已替换为「启动资金」**，见 §8.2.3c）/ 利息上限+2 花 2 / 博爱 2（每种牌型首次打出 +$3）/ 多一次弃牌 3 / 手牌+1 3 / 路人小丑 5（开局从本局池随机注入 1 张 Common；2026-11-18 审计后由 3 上调，避免低风险高净值）/ 多一格 3（消耗品槽 +1）/ 小丑槽+1 4 / 专精 4（选一种基础牌型开局 +1 级）。
- 每条字段 `id/name/desc/icon/axis/category/points|cost/effect/param`；`meta.limits` = {debuffs:3, buffs:2}。引擎对具体条目零知识，只认 kind 与 effect 词表（数据先行，补词表即亮）。

**effect 词表（引擎「危机合约 CC」段全文）**：`mod`（hands/discards/hand_size/joker_slots/consumable_slots，加算链）｜`money_start`｜`blind_reward`（过关奖励绝对覆盖，晚于 Stake 阶梯与挑战 rules）｜`shop_price_pct`（与 Stake 加算后同乘一次，先加价后折扣）｜`boss_scale`（仅 blindNo==2）｜`hand_type_mult`（types / mode=not_specialty，score_play 分数级乘区，breakdown kind="cc"）｜`reroll_free`｜`interest_cap`（加算，晚于 Stake/挑战 min 覆盖）｜`hand_type_money`｜`start_joker`｜`start_hand_level`。

**挂点（全部走既有加算/覆盖链，与牌组/赌注/挑战/Voucher 兼容）**：`effective_hands/hand_size/discards/joker_slots/_can_add_joker/effective_consumable_slots`（mod）；`new_session` 起始金（money_start）+ `_cc_start_inject`（专精升档走 `_planet_step` 与商店升级同源 → `start_joker` 走 `_give_random_joker` 同管线、槽满即停）；`interest_cap_of`；`discounted_cost`；`stake_blind_req`（boss_scale）；`_payout`（blind_reward）；`score_play`（hand_type_mult 税）；`play_hand`（博爱首打给钱）；`shop_action reroll`（免费重掷先于 Chaos the Clown 消耗）。

**限制/校验（服务端 `cc_check` 是 400 唯一口径，前端只是预检）**：一局最多 3 debuff + 2 buff；`sum(debuff.points) >= sum(buff.cost)`（透支 400；剩余点数不返还不换钱，只展示）；同 `axis` 的 debuff/buff 不能同选（反向互斥防左右手互倒）；同 `category` 全程最多 1 条；`param.requires_buff` 依赖缺失 400（偏科税→专精）；专精牌型必须 ∈ 基础 8 型（pair/two_pair/trips/straight/flush/full_house/quads/straight_flush，**不含高牌**）；start_joker 无空槽（slot_base = MAX_JOKERS + 牌组修正 + CC mod ≤ 0）400；**挑战局禁选 CC**（400 + UI 锁定）。本批数据里同轴对同时同类别（如 -1/+1 弃牌都是 cards 类），category 规则与 axis 规则互为冗余防线。

**会话/state**：快照 `ccDefs/ccDebuffs/ccBuffs/ccRisk/ccSpecialty`（+ 派生 `ccRerollFree/ccLovePaid`）；求值入口 `cc_sum(sess, effect, key)` / `cc_flag` / `cc_risk` / `cc_specialty` / `cc_hand_taxes` / `cc_blind_reward`；`state.cc = {risk, debuffs, buffs, specialty, left}`（没打合约/旧会话 = None）。终局战报带「（合约 Lv.X）」后缀（X = risk），`log_play` extra 增 `cc_risk/cc_specialty`；「1e14/1e20/1e24 纯净成就只认无合约局」属 §8.2.2 配套奖励层，本批未动成就语义（现有 rg_ 三成就不判 CC）。

**前端**：开局页第四张入口卡（`data-rgact="ccpick"`，选中显示「合约 Lv.X」+摘要，挑战选中时 disabled「挑战局禁用」）；CC 弹层 = 顶部预算条（风险等级/已用/剩余）+ 左 debuff 右 buff 两列（≤520px 单列）+ 专精 8 型 chips + 完成（不可行组合时禁用并带原因文案）；点选时拦截数量/同轴/同类（rgMsg），预算/依赖/专精在完成时统一检查（可修组合不拦点选）；选择存 `localStorage gq-rogue-cc`（确认才落盘，关弹层即弃）；局内左栏「合约 Lv.X」徽章（title 带全部条目与剩余点）；终局屏加「危机合约」行。

**验收（全绿）**：`python validate.py` / `python tests/rogue_tests.py`（2799 PASS，CC 组 19 测试覆盖数据表合法性/点数经济/数量上限/同轴/同类/挑战禁选/偏科税依赖/专精开局+1 级/博爱首打给钱/随机 Common 注入/免费重掷/商店加价/Boss 加压/小盲无奖励/手头紧/mods/利息/路由 400 全家族/终局标记/旧会话零漂移/前端静态检查）/ `python tests/scenario_tests.py`（141/141）/ `python regress.py --check`（207 条全对；新增 GET/POST `/api/rogue/cc` 进基线，已 `--save --force` 重存）/ `node tools/preview_conformance.js`（194/194）/ `node --check js/rogue.js`。浏览器隔离实例（GQ_STATE/GQ_PLAYLOG 指临时文件）人工过一遍：选合约（3 debuff + 2 buff + 专精对子）→ 开局徽章 Lv.9 / 手数 3 / 对子 L2 → 认输终局行「危机合约 合约 Lv.9 · 剩 3 点」→ 战报带（合约 Lv.9）→ 挑战锁 CC / 同轴与数量点击拦截 / 专精未选时完成禁用。

状态：**CC1 已落地**（2026-11-17）；后续新增/调整 debuff 与 buff 只改 `data/rogue_cc.json`（新 effect 需先补引擎词表）。

**平衡审计工具（2026-11-18 追加，tools/cc_audit.py + tests/cc_audit_tests.py）**

> 临时立项的长期工具：快速回答「固定最优解 / 白送点数 debuff / 过强组合 / 单组合影响」。纯离线只读（引擎纯函数 + 两份 data json），不接 UI、不动线上接口（regress 211 条零漂移已验）。改动文件：`tools/cc_audit.py`（新）、`tests/cc_audit_tests.py`（新，69 测试）、`docs/INDEX.md`（tools 表登记）。

**用法**：`python tools/cc_audit.py` 全量审计（1524 合法组合 × 9 流派，约 5s；路人小丑 cost 5 后）；`--combo 'cc_boss_up,cc_pair_tax+cc_free_reroll,cc_joker_slot_up'` 单组合逐流派影响（'+' 前 debuff 后 buff，非法组合直接给 cc_check 文案）；`--json` 机器可读结论；`--out 路径` 全组合×全流派矩阵落盘；`--seed` 换 seed 做稳健性对照（换 seed 结论可能微动，拍板前建议至少两个 seed）。测试 `python tests/cc_audit_tests.py`（69 PASS，覆盖枚举数量锚定/非法排除/9 流派基线/组合评估挂点/审计检测函数合成数据/--combo 与 --json 路径）。

**口径**（文件头同文）：每流派 = 固定 seed(20261118) + 固定 8 张手牌（按有效手牌上限截断，核心牌型排最前）+ 固定小丑（超有效槽位截断；CC 随机注入的小丑排后面）+ 固定核心牌型等级（专精 buff 的 +1 级另加）。单手分走引擎 score_play 全管线（税/专精升档/注入小丑真实生效）；压力分/增益分只折算**不进计分公式**的资源经济效果（mod：hands ±1→30 / discards ±1→12 / hand_size ±1→8 / joker_slots ±1→25 / consumable_slots ±1→6；money_start $1→1.5；blind_reward $1→2；shop 1%→0.4；boss 1%→0.6；reroll_free 1→5；interest_cap $1→3；hand_type_money $1→1.2），进分数的效果（税/专精/路人小丑）由分数变化率体现不重复折算；综合净值 = 分数变化% + 增益 − 压力（排序启发，勿当强度结论——% 与点数分纲不同，混排是有意的「值不值」口径）。流派：对子/三条四条/顺子/同花/同花顺/葫芦/高牌钢铁/玻璃多彩爆发/经济 9 个。

**审计结论（2026-11-18，默认 seed 20261118 + seed 777 对照）**

- **白送点数 debuff（单条边际损失 ≤1 的流派数）**：三条税类全线命中——偏科税 7/9 流派损失 0（专精主牌型被豁免；只对高牌/多彩两流派有 ≈10 损失，因其专精保不了高牌）、对子税 7/9、同花税 7/9（未命中的流派完全免费）。这是「定向税」设计的直接后果：玩家永远选不打自己牌型的税，11 条 debuff 里 3 条对多数流派是免费点。其余 8 条（小盲无奖励/手头紧/少弃牌/牌少两张/商店加价/Boss 加压/少出牌/尺寸紧凑）单手分口径损失与流派无关，压力分恒定 6/6/12/16/8/9/30/25。
- **固定最优解模式**：非命中税流派的最优解高度收敛为「Boss 加压 + 对子税(或同花税) → 免费重掷 + 小丑槽+1」（Lv.5，压力 9 / 增益 30）——默认 seed 5/9 流派 Top3，seed 777 升到 7/9 成统治级（78%，唯一过 60% 阈值的组合）。专精流派（对子/三条/顺子/同花/同花顺/葫芦/经济 7 个）最优解全是「偏科税+专精」套利（Lv.7–8）：分数不降反升（+11~65%，专精开局 +1 级盖过被豁免的税），偏科税的 3 点等于倒贴买最强 buff 的起步金。
- **点数经济**：默认 seed 下存在一批 Lv≤3 低风险高净值组合，全部由「路人小丑」驱动（该 seed 抽到 rg_sly，含对子手 +50 筹码，小基线流派分数 +83%）；seed 777 下无低风险高收益组合。→ 路人小丑（cost 3）价值随 seed 方差大，是唯一「时强时白送」的 buff。**2026-11-18 处理：cost 3 → 5**，压掉 Lv≤3 低风险高净值档；多 seed 复测仍建议保留在观察名单。
- **建议调价（供拍板，本批未改数据）**：① 偏科税建议让专精牌型也吃微税（如 ×0.95）或降低点数，把「偏科税+专精 = 净赚」收敛到净 0——这是当前最明显的套利位；② 对子税/同花税白送面 7/9，若不希望免费点可给非命中流派留一点全局代价，或接受「定向税」定位（3-debuff 上限与同类限 1 已压住免费点总量，白拿 2 点最多推进到免费重掷档）；③ Boss 加压 +3 在单手分口径 0 损失，真实成本在通关率——后续可用 deck_sim 挂 CC 组合跑通关率对照再定；④ 路人小丑先观察，调价前多 seed 对照（工具 --seed 即为此准备）。

### 8.2.3b CC 词条第二批落地（CC2，2026-11-18 开工，任务拍板表逐条落地 + 多 seed 审计）

> 实现范围 = 第二批 14 debuff + 12 buff（数据驱动，词表扩到 25 个 effect）+ 13 个新引擎挂点 + 审计工具流式化 + CC 组 12 个新测试。改动文件：`data/rogue_cc.json`（26 debuff + 22 buff，含 pack_reroll 1+1）、`gq/games/rogue_core.py`（「危机合约 CC」段词表与挂点扩展）、`tools/cc_audit.py`（新权重 + 流式评估 + 枚举剪枝）、`tests/rogue_tests.py`（CC2 组 12 测试）、`tests/cc_audit_tests.py`（99 测试）、`docs/DATA.md` / `docs/INDEX.md`、`regress_baseline.json`（`/api/rogue/cc` 列表随词条变化，已 `--save --force` 重存）。

**词条全表（CC2 新增 26 条，定价 = 审计口径校准后拍板）**

debuff 14 条：

| id | 名称 | 点数 | effect / param | 定位 |
|---|---|---|---|---|
| cc_cons_slot_down | 格子紧张 | 2 | mod consumable_slots:-1 | 资源（slots 类与小丑槽-1 互斥） |
| cc_reroll_up | 重掷税 | 1 | reroll_price n:2（cat=reroll，可与商店加价/免费重掷同选） | 经济细税 |
| cc_interest_down | 低息 | 1 | interest_cap n:-1 | 经济（economy 类槽位） |
| cc_reward_down | 过关缩水 | 1 | blind_reward {small:2,big:3,boss:4} | 经济（每关 -$1，全期 ≈-$24） |
| cc_pack_up25 | 包价上浮 | 1 | pack_price_pct 25 | 经济（独立 pack 类，可与 shop 类叠加） |
| cc_cons_up40 | 货架加价 | 1 | consumable_price_pct 40（$3→$4） | 经济（独立 cons 类） |
| cc_fd_start | 迷眼 | 1 | start_fd n:1（每关 1 张手牌面朝下，信息税不改计分） | 节奏 |
| cc_first_play_tax | 首手失手 | 2 | first_play_mult 90（每关首手 ×0.9，丢垃圾手可对冲） | 节奏 |
| cc_stone5 | 磐石开局 | 3 | start_enh {stone,5}（牌组 5 张变石头，跨关持久） | 牌组构成 |
| cc_straight_tax | 顺子税 | 2 | hand_type_mult [straight] 85 | 定向税（同花顺归同花税） |
| cc_full_house_tax | 葫芦税 | 2 | hand_type_mult [full_house] 85 | 定向税 |
| cc_trips_tax | 三条税 | 2 | hand_type_mult [trips,quads] 85 | 定向税 |
| cc_hands_down2 | 高压双锁 | 7 | mod hands:-2 | 高档风险（cards 类与 -1 变体互斥） |
| cc_boss_up30 | Boss 重压 | 6 | boss_scale 30 | 高档风险（boss 类与 +15% 互斥） |

buff 12 条：

| id | 名称 | 花费 | effect / param | 定位 |
|---|---|---|---|---|
| cc_start_cons | 开局补给 | 2 | start_consumable {any,1}（塔罗/星球等权，幻灵不进 any 池） | 资源 |
| cc_pack_half | 首包半价 | 1 | pack_discount_once 50（免费包不消耗；本局一次） | 资源 |
| cc_reroll_down | 重掷降价 | 2 | reroll_price n:-1 | 资源（shop 类与免费重掷/商店折扣互斥） |
| cc_shop_down | 商店折扣 | 2 | shop_price_pct -10（词表首见负加价；与商店加价同轴互斥） | 资源 |
| cc_boss_money | 击破赏金 | 4 | boss_kill_money 3（每 Boss +$3） | 节奏（boss 类与 Boss 加压/重压互斥——防「自加压自领赏」混淆） |
| cc_ante_money | 里程碑 | 3 | ante_money {every:3,money:5}（每 Boss 关打完 +$5） | 节奏（economy 类槽位） |
| cc_first_skip_money | 首跳奖金 | 2 | first_skip_money 5 | 节奏（skip 类独占） |
| cc_first_use_money | 首用奖金 | 2 | first_use_money 5（愚者也算用过） | 节奏（cons 类与货架加价互斥） |
| cc_type_reward | 专型过关奖 | 3 | hand_type_reward {[pair,two_pair],2}（重复过关 +$2，补最强打击面最弱的 build） | 牌型（handtype 类与博爱互斥） |
| cc_streak_money | 连击奖金 | 3 | streak_type_money 2（连续两手同型 +$2，跨关也算连续） | 牌型 |
| cc_uncommon_joker | 稀客小丑 | 7 | start_joker {uncommon,1} | 高档资源（slots 类与路人小丑互斥） |
| cc_start_steel | 钢铁开局 | 4 | start_enh {steel,2} | 高档资源（deck 轴与磐石互斥） |

**新 effect 词表（14 个，全部数据驱动、旧会话零漂移）**：`reroll_price`（重掷起价 ±$，与 Stake/挑战同一条 max(0,…) 链）｜`pack_price_pct`｜`consumable_price_pct`｜`start_fd`（每关随机 n 张手牌 fd，复用 Boss fd 语义，不改计分）｜`first_play_mult`（每关首手 ×pct，score_bp 分数级乘区，`ccFirstPlayed` 每关重置；score_play 保持只读、标记由 play_hand 写）｜`start_enh`（开局整副牌随机 N 张贴增强，cardMods 持久化，选牌先离池防重复、压回牌尾不动牌组组成）｜`start_consumable`（kind=tarot/planet/spectral/any，any=塔罗+星球等权；`_give_random_kind` 走 `_give_consumable` 同管线，槽满/池空/休眠即停）｜`pack_discount_once`（本局首包 (100-pct)% 折，`ccPackHalfUsed` 去重，免费包 cost=0 不消耗）｜`boss_kill_money`｜`ante_money`（blindIndex 取模）｜`first_skip_money`｜`first_use_money`（愚者复制也算用过）｜`hand_type_reward`（过关牌型 ∈ types → 本关奖励 +$，`_payout` 读 lastHandType，gain 明细加 `ccTypeReward` 键）｜`streak_type_money`（连续两手同型 +$，`ccLastType` 跨关持续）。另有 `shop_price_pct` 支持负值 = 折扣（`cc_shop_price_pct` 去掉 max(0,…) 夹，`discounted_cost` 负 pct 打折且结果夹 ≥$1——现行数据只有 +20%，语义零漂移）。

**会话新增运行时字段（全走 .get 兜底）**：`ccFirstPlayed`（首手标记，每关重置）/ `ccPackHalfUsed` / `ccSkipPaid` / `ccUsePaid` / `ccLastType`。

**任务表逐条交代（含未落地项与理由，全部不静默跳过）**

- debuff：资源类 7 条全落（重掷价/利息/过关奖励/商店/包/货架/消耗品槽）；节奏类落 3（面朝下/首手/石头），**「每关结束弃 1 张手牌」未做**——本引擎每关开始整副牌重洗 + 手牌补满（`_advance_blind` → `_new_deck` → `_deal`），关底弃牌是严格 no-op，等价效果已被「手牌上限 -2」覆盖；牌型类落 3（顺子/葫芦/三条），**「四条税」未做**——四条在 9 流派审计口径里几乎无人打出，是「全流派白送」的极端形状（比定向税更糟），不做；高档风险落 2（出牌 -2 / Boss +30%），**「-2 弃牌 / -2 手牌 / 小丑槽 -2 / 商店 +40%」未做**——全是既有 1 档变体（cards/slots/shop 类槽互斥），只加深菜单不新增机制，后续有需要各是一条 JSON。
- buff：资源类 4 条全落；节奏类落 4（击破赏金/里程碑/首跳/首用），**「首次击败 Boss +$10」未做**——与击破赏金同槽位（boss 类）且全期收益严格劣于后者，二选一没有信息量；牌型类落 2（专型过关奖/连击），**「指定牌型首次打出 +$」未做**——博爱（hand_type_money）的子集变体，且 handtype 类槽已 3 选 1；高档资源落 2（稀客/钢铁），**「消耗品槽 +2 / 小丑槽 +2」未做**——同上，纯菜单深度，slots 类槽已 6 选 1。

**审计工具升级（CC2 同批）**：组合空间从 1524 涨到 150052，全量×9 流派约 135 万行——`run_audit` 改**流式**（每流派 Top3 堆 + 低风险行全留，检测输入与全量排序口径逐位一致，内存从 ~2GB 降到 ~20MB，`res["rows"]` 只含保留行）；`enumerate_combos` 加 category/axis/点数增量剪枝（18s→5s，结果与逐个 cc_check 逐位一致）；压力/增益权重补 CC2 全部 effect（reroll_price $1→3、pack 1%→0.12、货架 1%→0.15、start_fd 1→4、石头 1→3、钢铁 1→6、开局补给 1→4、首包 1%→0.06、触发型奖金 $1→1.2 面值折算）。**已知口径盲区**：击破赏金/里程碑/连击这类复发性收益按 param 面值折算（不含触发次数），审计系统性低估它们——真实验证靠多 seed Top 表 + 玩家实测，不在单手分口径里。

**审计结论（4 seed：20261118 / 777 / 1234 / 8888）与调价记录**（数字见下方审计快照与结论段；调价过程共 5 处：① 货架加价 30%→40% 并改名 `cc_cons_up40`——$3 货价 ×1.3 整数取整后仍 $3，debuff 完全不生效，40% 才是真实 +$1；② `cc_reroll_up` category shop→reroll——原设计与免费重掷同类互斥，与 desc「可与免费重掷同选」矛盾，分槽后轴冲突仍挡反向对；③ `cc_reward_down` 参数按真实基线 $3/$4/$5 各 -$1 → $2/$3/$4（初版误把小盲当 $4）；④ **首跳奖金 / 首用奖金 cost 1→2（seed 20261118 首轮审计后）**——定向税白拿的 2 点原本能直换两个 $5 一次性奖金（798 行 loose），调价后收口到「免费重掷+首包半价」（342 行），恢复 CC1「白拿 2 点最多到免费重掷档」的接受边界；⑤ 其余词条一次定价到位，未在审计后回调）

**deck_sim 完整局模拟（CC2 同批：`tools/deck_sim.py` 加 `--cc 'd1,d2+b1,b2'`，与 cc_audit 同语法、开局前 cc_check 把关、消耗品池一并挂载；无 `--cc` 路径零漂移）**

对照口径：同 seed0（20261114 起、步长 7919 配对）各 300 局，贪心 bot，mult 0.8：

| 组合 | 合约 Lv | 三章通过率（9/12/15 关） | 到达率（6/9/12） | 单关收入 | 局时长 |
|---|---|---|---|---|---|
| 无合约基线 | – | 65.3 / 44.7 / 39.3 | 88.7 / 48.7 / 42.7 | $8.4 | 6.4 min |
| 磐石开局+重掷税 → 击破赏金 | 4 | 28.3 / 21.3 / 17.7 | 51.0 / 23.0 / 20.0 | $8.6 | 4.1 min |
| 迷眼+首手失手+磐石开局 → 里程碑 | 6 | 25.7 / 20.7 / 15.7 | 47.3 / 21.0 / 17.7 | $8.8 | 3.9 min |
| 高压双锁+Boss 重压 → 里程碑+首跳奖金 | 13 | 12.7 / 5.3 / 4.0 | 50.0 / 8.7 / 5.0 | $5.8 | 1.6 min |

结论：CC2 词条在完整局口径下有真实牙齿——Lv4 就把三章通过率砍到基线一半以下，Lv13 近乎劝退但到达率仍 50%（对齐 RW 首通层「深度的价值」）；击破赏金/里程碑的经济补偿在 bot 口径下没有把收入抬高（提前死 = Boss 少 = 赏金少），不存在「合约越凶赚越多」的口子。贪心 bot 不会针对合约调整构筑，人类玩家通过针对选卡可以把曲线拉回一部分，所以上表是「上界损失」不是「预期损失」。

**审计结论（2026-11-18，4 seed 全量：20261118 / 777 / 1234 / 8888，每 seed 184335 组合 × 9 流派 ≈ 8 分钟）**

- **跨 seed 稳定结构**（4 seed 全部一致）：① 非专精流派最优解仍是 CC1 记录的「Boss 加压 + 定向税 → 免费重掷 + 小丑槽+1」家族（Lv.5 净值 21），只是税位从 3 选 1 变 5 选 1（顺子/葫芦/三条税加入同一 handtype 槽），seed 777 下该家族最优成员「Boss 加压+葫芦税」6/9 成统治级（67%）——**比 CC1 记录的 7/9（78%）反而扩散了一档**，不是 CC2 引入的新统治；② 专精流派最优解仍是「偏科税 + 专精」套利（CC1 建议① 待拍板），CC2 的磐石开局/稀客小丑作为高位填充与它同框（偏科税+磐石+Boss 重压+专精+稀客，Lv.11）。
- **白送点数（free 判定）**：6 条定向税全部命中（偏科/对子/同花 7/9 流派白送，顺子/葫芦/三条 8/9——每条新税恰好 1 个流派真交税，与 CC1 同一设计定位）。CC2 新增的非税 debuff 无一命中 free 判定（迷眼 4/首手 -10% 分数/磐石 15/货架 6/包 3.75/重掷税 6/低息 3/过关缩水 6/双锁 60/Boss 重压 18，压力分均 >1）。
- **低风险高收益（loose）**：4 seed 逐位一致——342 行 / 45 个不同组合，全部同构：「1 点真税（低息/包价上浮/重掷税，压力 3~6）+ 2 点定向税 → 3 点 buff（多一次弃牌 benefit 12 为最大档）」，Lv.3 净值 9。首跳/首用奖金最初定价 1 点时曾出现「定向税(2) → 首跳+首用 = $10 白拿」的更差形状（798 行），**2026-11-18 调价 1→2 后收口**：现在 2 点白拿最多推进到「免费重掷 + 首包半价（净值 8）」或「多一次弃牌（差 1 点由真税补）」，与 CC1「白拿 2 点最多推进到免费重掷档」的接受口径一致且边界略有外溢（$2），余量可接受、不再回调。
- **CC2 新 buff 全部缺席 Top/高频**（首跳/首用/里程碑/首包/击破赏金/连击/专型奖/开局补给）：审计单手分口径看不见复发性收益与开局资源（已知盲区，见上），它们的真实价值由 deck_sim 完整局对照与玩家实测补位——模拟显示击破赏金/里程碑不构成「合约越凶赚越多」的口子。
- **观察名单（不调价，等玩家实测）**：① 稀客小丑（cost 7）：注入随机流的 seed 方差大（4 seed 单手 delta +18%~+265%，flower_pot/seeing_double 这类条件乘区被固定场高估、constellation/throwback 这类成长卡被低估），与 CC1 路人小丑同款问题；若实测过强，先调 7→9。② 首跳奖金（cost 2）：跳关的机会成本（放弃过关奖励 + 节奏）bot 口径低估，人类玩家跳关更克制，实际可能偏贵。③ 里程碑/击破赏金：多 seed 均未进 Top，纯看玩家经济流实测。

**2026-11-18 追加 `pack_reroll`**：新增一对同轴词条——buff「整架重排」（cost 4，重掷时刷新未售出的补充包位，已售出的包位保持空）与 debuff「空架」（points 4，本局商店完全不上架补充包——重掷也不补；mode=none）。挂点 `shop_action("reroll")`：`refresh` 只替换 `shopPacks` 中 `key` 非空且非 `free` 的位，`clear` 清空同样条件、`none` 开店即无包位（重掷也不补）；已售出位 `key=""` 永不补、免费包不参与。无该词条时保持 Balatro 原版「重掷不刷新包位」零漂移。测试：`t_cc_pack_reroll`（refresh 未售出/已售出保持空 + none 开店/重掷都无包位、买包被拒）。

### 8.2.3c CC 一次性词条替换批（CC3，2026-11-18，用户反馈「第一次 xxx 太弱，几乎没人选」）

> 用户实测反馈：突发的「第一次」收益只有 $3–5，放在 1–2 点价位上被「多一次弃牌 / 利息上限+2」这类全期收益完全压制。本批把 5 条一次性词条换成**可复现/构筑向**版本；行数仍为 26 debuff + 22 buff（合法组合 184335 → 174500，启动资金 cost 2→3、空架重做+4 / 整架重排 4 后），旧词条 effect 语义保留在引擎里，旧会话 `ccDefs` 快照照常生效。

| 旧（移除出数据表） | 旧值 | 新（id 换新） | 花费 | effect / param | 定位 |
|---|---|---|---|---|---|
| cc_first_play_tax 首手失手 | +2 | **cc_blind_tax 盲注加码** | +2（debuff） | all_blind_scale pct:8（所有盲注目标分 ×1.08，与 Boss 加压叠乘） | 全局目标税，不能再靠丢一手垃圾牌对冲 |
| cc_free_reroll 免费重掷 | 1 | **cc_start_money 启动资金** | 3 | money_start n:6（开局 +$6，吃利息） | 全流派即战力，替代一次性省 $4–5 |
| cc_pack_half 首包半价 | 1 | **cc_pack_choose 开包多选** | 3 | pack_choose_plus n:1（所有补充包 choose +1） | 构筑向：普通包 1→2、Mega 2→3 |
| cc_first_skip_money 首跳奖金 | 2 | **cc_skip_money 跳关津贴** | 3 | skip_money_each money:4（每次跳关 +$4） | 把跳关从纯拿标签变成可滚经济路线 |
| cc_first_use_money 首用奖金 | 2 | **cc_use_rebate 消耗品回扣** | 2 | use_money_each money:2（每次成功使用消耗品 +$2） | 消耗品流专属收益（一局 6–10 张 ≈ $12–20） |

**引擎挂点**：`stake_blind_req`（all_blind_scale，排在 boss_scale 之后逐次乘算）；`shop_view` / `pendingPackChoose` / `open_pack`（pack_choose_plus：`choose = min(包张数, 基础 choose + CC 加算)`，展示与开包校验同源）；`skip_blind`（skip_money_each 每次直发，不参与利息）；`_cc_first_use_pay`（use_money_each 每次成功使用，与旧 first_use_money 并存）；`money_start` 复用开局现金链。

**道具同批（用户同一条反馈）**：回收购物袋「本局第一次卖小丑 +$8」→「**每次卖小丑 +$4**」；免费重掷券「本局第一次重掷免费」→「**每个商店第一次重掷免费**」（`reroll_free_shop`，`_open_shop` 重置 `itemRerollFree=1`）。`itemSellPaid` 字段仅兼容保留，不再读写。

**挑战局锁定（同批修复，2026-11-18）**：选中挑战后，入口卡不再展示之前存的「合约 Lv.X / 已携带道具」，统一显示「挑战局禁用」；`rgNew` 的 `cc` 字段在挑战局传 `null`（道具原本就不传）。此前 CC 选择会照旧提交，服务端 `cc_check` 直接 400「挑战局不能选危机合约」，挑战局根本开不了；现在挑战局正常开局、合约与道具都不生效，本地选择保留，取消挑战后原样恢复。

**兼容/验收**：新 id 只影响新开局；旧会话 `ccDefs` 快照仍能命中旧 effect（first_play_mult/pack_discount_once/first_skip_money/first_use_money 的引擎语义与测试保留）；`python validate.py` / `rogue_tests` 3354 / `scenario_tests` 141 / `regress --check` 211（`/api/rogue/cc` 列表已重存基线）/ `cc_audit_tests` 104 全绿。平衡审计（174500 组合 × 9 流派）结论见下方。

**CC3 审计（seed 20261118，174500 合法组合 × 9 流派）**：无统治级组合（≥60% 流派 Top2 = 0）；「消耗品回扣」进三条/四条流 Top1（净值 +27.6，增益 9.6），「启动资金」进经济流 Top2/3。「空架」重做为「本局商店不上架补充包」后，单条边际损失 8.0（正常，不再是白送），但仍作为高点数税源进 5/9 流派 Top3（+4 点换 8 压力）；「整架重排」cost 4 未进 Top——审计固定场测不到刷包收益，属已知盲区。低风险高收益只剩 Lv.3 的「定向税 + 启动资金」8 行；启动资金初版 cost 2 时 Lv.2 就能白拿（145 行 loose），上调 2→3 后 loose 全部落在 Lv.3。

> **v4 完整策划（2026-11-18 拍板、未开工）见 [ROGUE-CC-V4.md](ROGUE-CC-V4.md)**：五档成就、挑战色标与全清条件、首通+高难重复津贴、首通状态 UI、设置卡身份色、原版无尽曲线、多阶段 Boss；本节的 CC2/CC3 定价是它的前序实现。

### 8.2.4 道具系统落地（IT1，2026-11-18 开工，§8.2.1 首批 5 条全量实现）

> 实现范围 = 任务拍板表 5 条道具全量 + 账号库存 + 积分商城 + 开局携带 + 局后随机掉落；「开局携带指定小丑 / reroll 刷新卡包」两个 §8.2.1 待拍板想法本批不做（start_joker 词表已铺好管线，指定小丑只差 param.id 语义）。改动文件：`data/rogue_items.json`（新）、`rogue_core.py`（「道具 ITEM」段）、`rogue.py`（路由/校验/库存事务/掉落结算）、`js/rogue.js` + `index.html`（入口卡/商城弹层/徽章/终局掉落行）、`tests/rogue_tests.py`（ITEM 组 10 个测试）、`regress.py`（flows + API_PATHS 补 `/api/rogue/items` 与 `/api/rogue/items/buy`，基线重存 211 条）。

**数据（data/rogue_items.json，5 条）**：回收购物袋 $100 可掉（sell_bonus，**每次卖小丑 +$4**，2026-11-18 CC3 批由「首卖 +$8」改为每次）/ 备用计划 $80 可掉（mod discards +1）/ 免费重掷券 $100 可掉（**reroll_free_shop，每个商店首次重掷免费**，2026-11-18 CC3 批由「全局一次」改为每店重置）/ 路人小丑 $150 可掉（start_joker，开局随机 Common ×1）/ 手牌夹 $180 仅商城（mod hand_size +1）。每条字段 `id/name/desc/icon/rarity/price/effect/param/droppable`；`meta.cap=9`（每种库存上限）、`meta.drop`（掉落口径）。rarity 字段本批只留档不参与权重（高风险模式提高稀有度权重留后续批次）。引擎对条目零知识，只认 effect 词表与 param 键。

**effect 词表（引擎「道具 ITEM」段全文）**：`mod`（discards/hand_size，加算，与牌组/赌注/挑战/CC 同一条加算链）｜`sell_bonus`（param.money，**本局每次卖小丑额外 +$**；2026-11-18 CC3 批由首卖去重改为每次，`itemSellPaid` 字段仅保留给旧快照）｜`reroll_free`（param.n，本局商店免费重掷 n 次、不推高价；旧词条保留给旧快照）｜`reroll_free_shop`（param.per_shop=1，**每个商店第一次重掷免费**，`_open_shop` 时把 `itemRerollFree` 重置为 1；与 CC 免费重掷各自独立计数）｜`start_joker`（param {rarity,count}，开局随机注入，走 `_give_random_joker` 与 CC/Riff-Raff 同一管线，槽满/池空即停）。求值统一入口：`item_flag(sess, effect)`（开关）/ `item_sum(sess, key)`（携带道具 param[key] 求和；开局最多带 1 个 = 单值，代码按多带形状写，后续放开槽位零改动）。

**账号库存与事务**：`passes[pid]["rogue_items"] = {item_id: count}`，每种上限 9（`rogue.ITEM_CAP`，唯一权威口径）；不可交易、不可赠送。购买 `POST /api/rogue/items/buy`：扣积分（现有积分账本语义：pts 直接扣 + `economyLedger 'rogue_items' Recovered` 记账，不允许负积分）与库存 +1 在同一 `LOCK + save_state` 事务；积分不足 / 未知 id / 库存满一律 400。开局携带 `POST /api/rogue/new {item}`：单次最多 1 个；未知 id / 挑战局带道具 / 库存为 0 一律 400；**开局成功才扣库存**（校验 + 扣减 + 建会话同一 LOCK 块、一次 save_state，不存在会话开了库存没扣的中间态）。

**掉落（服务端判定，seed 派生不读系统随机）**：终局结算 `_settle_over` 里 `item_drop_pick(sess, defs)`——打穿主局（cleared3，Ante 8 Boss 击破后的局）35%、普通打完一局（手牌耗尽自然终局）15%；**认输（concede 路径，`conceded=True`）与弃局（会话 TTL 过期不结算）不掉落**。掉落池 = `droppable:true` 条目按 id 序等权；库存满（≥9）不掉（防御，不补发）。掉落写账号库存（与结算同事务）+ 终局回包 `state.drop` / `play` 回包 `drop` + 战报带「掉落：xxx」+ `log_play` extra 增 `item/drop`。掉落与是否携带道具无关（没带也能掉）。

**会话/state**：快照 `itemDefs/itemId`（+ 派生 `itemRerollFree`；`itemSellPaid` 旧字段仅兼容保留）；`state.item` = 携带道具展开（`{id,name,desc,icon,rarity}`，没带/旧会话 = None）、`state.drop` = 终局掉落展开（没掉 = None）。旧会话零迁移：无 itemId 字段 = 全部道具挂点原样、state.item/state.drop = None。**不直接改计分公式，不加伤害倍率**——5 个挂点全部落在弃牌数/手牌数/重掷价/卖钱/起始注入这类节奏资源位。

**前端**：开局页第五张入口卡（`data-rgact="itempick"`，显示未携带/已携带 + 道具名，挑战选中时 disabled「挑战局禁用」）；道具商城弹层 = 顶部积分/携带状态条 + 道具卡列表（icon/名称/稀有度 tag/价格/效果/库存 N/9/可掉落标注）+ 每卡「购买」「携带 / 取消携带」；购买按钮带禁用原因（积分差多少/库存已满）与请求中 loading 禁用态（`itemBusy` 防连点重复扣分），成功 toast + 就地刷新；携带写 `localStorage gq-rogue-item`，回开局页入口卡更新；局内左栏「道具」徽章（title 带效果说明）；终局屏加「携带道具」与「掉落」两行。开局页道具数据随弹层懒加载（rgLoadItems），未开商城不发请求之外的额外开销。

**验收（全绿）**：`python validate.py` / `python tests/rogue_tests.py`（2944 PASS，ITEM 组 10 测试覆盖数据表合法性/词表/坏行归一/旧会话求值中性/+1 弃牌/+1 手牌与 CC 同链/免费重掷与 CC 独立计数/首卖 +$8 与 jokersSold 清零不重发/随机 Common 注入与槽满池空/路由 400 全家族与库存事务/掉落确定性与掉落池/主局掉率统计/结算落账与战报 log/认输不掉/库存满不掉/幂等/旧会话零漂移/前端静态检查）/ `python tests/scenario_tests.py`（141/141）/ `python regress.py --check`（211 条全对；新增 GET/POST `/api/rogue/items` 与 `/api/rogue/items/buy` 进基线，已 `--save --force` 重存）/ `node tools/preview_conformance.js`（194/194）/ `node --check js/rogue.js`。浏览器隔离实例（GQ_STATE/GQ_PLAYLOG 指临时文件）人工过一遍：购买道具 → 携带开局（入口卡更新 + 局内徽章）→ 库存 -1 → 局内效果生效（弃牌 4 / 手牌 9）→ 自然终局结算掉落行与战报 → 挑战选中道具入口锁定。

状态：**IT1 已落地**（2026-11-18）；后续新增/调整道具只改 `data/rogue_items.json`（新 effect 需先补引擎词表）；「指定小丑进局 / reroll 刷新卡包」留后续拍板。

### 8.2.5 难度奖励层落地（RW1，2026-11-18 开工，§8.2.2 配套奖励层全量实现）

> 实现范围 = §8.2.2「配套难度奖励层」三类首通（赌注/挑战/危机合约）+ 成就 8 枚 + 掉落稀有度权重 + 纯净局/高难局标记。改动文件：`data/rogue_challenges.json`（21 行全加 `reward_pts` + meta.reward 分档口径）、`rogue_core.py`（「难度奖励层 RW」段：奖励表/难度折算/掉落权重纯函数 + `challenge_defs` 快照透传 `reward_pts` + `item_drop_pick` 两级抽取）、`rogue.py`（`_settle_over` 首通发放与统计埋点/战报标记/`state.rewards`+`state.pure`、挑战列表行带 reward_pts）、`gq/points.py`（ACH_DEFS + conds 加 8 枚）、`js/rogue.js`（终局首通行/纯净局行/挑战卡「首通 +N」）、`tests/rogue_tests.py`（RW 组 9 个测试）。**无新路由、无新数据文件**。

**首通口径（全在终局结算 `_settle_over`，同一 LOCK+save_state 事务内查 key → 发分 → 记 key）**

- 认输（`conceded=True`）与弃局（TTL 不结算）一律不发、不记 key、不写 RW st 统计——「认输不算打穿/完成」与首通同一口径；自然终局（手牌耗尽 or 打穿主局后继续打到终局）才结算。
- **赌注**：打穿主局（`cleared3`，Ante 8 Boss 击破后的局）且 stake num ≥ 1 → 红 +20 / 绿 +50 / 黑 +70 / 蓝 +90 / 紫 +120 / 橙 +160 / 金 +220；白色不发也没有 key；key `stake:<num>`。
- **挑战**：目标达成（`chWon`，clear3/depth/hand_score 目标纯派生）→ 按 `data/rogue_challenges.json` 每行 `reward_pts` 发放；key `challenge:<id>`。分档 60（简单/普通规则：fifteen_minute_city、on_a_knifes_edge、monolith 三条因本站未实现核心机制=准普通局，x_ray_vision、luxury_tax、five_card_draw）/ 100（中等：rich_get_richer、mad_world、non_perishable、medusa、double_or_nothing、inflation、bram_poker、fragile、cruelty）/ 150（高难/特殊开局：the_omelette、typecast、blast_off、golden_needle、jokerless、long_night）——分档理由逐条写进数据文件 `meta.reward`。
- **危机合约**：`ccRisk ≥ 1` 且 `depth ≥ 4`（撑过 Ante 2 Boss 位）→ Lv1 +20 / Lv2 +40 / Lv3 +80 / Lv4 +120 / **Lv5+ 统一 +200 记 `cc:5`**；key `cc:<risk>`。合约 buff 本身已是局内奖励，不加局内伤害加成。
- **一次性、不进收益曲线**：同「迎新 +180」一次性口径（曲线是防刷每日重复收入的，首通一人一份总量有界），`rec["pts"] +=` + `economyLedger 'rogue_rewards' Issued` 记账；R1 匿名不发由 `registered_pass` 兜住。**重复通关只给基础 earned 曲线结算，不再发首通**；不发每周/赛季倍率。
- 账本 `passes[pid]["rogue_rewards"] = {key: 1}`：查 key、发分、记 key 三步同一事务，不存在「分发了 key 没记」或「key 记了分没发」；发放前 key 不存在才发，重复 = 展示不发。

**统计 / 成就支撑（st 键，写入侧认输全挡）**：`rogue_stake_clear`（打穿主局的最高赌注 num，st_max）/ `rogue_challenge_done`（已完成挑战 id 去重并集）+ `rogue_challenge_done_n`（数量）/ `rogue_cc_risk_best`（自然终局最高风险，st_max）/ `rogue_max_hand_pure`（纯净局最高一手——为 1e14/1e20/1e24 三枚铭牌预留的「非纯净局可排除」口径：**当前成就判定暂读 `rogue_max_hand` 不改逻辑**，后续切换只改 points.py 三行）。

**成就 8 枚（只按里程碑给，不每个难度一枚；文案带群味）**：`rg_stake_green` 加档起步（打穿主局赌注 ≥ 绿）/ `rg_stake_purple` 紫到发光（≥ 紫）/ `rg_stake_gold` 金光护体（≥ 金）/ `rg_challenge_5` 挑战常客 / `rg_challenge_10` 挑战专业户 / `rg_challenge_20` 挑战全制霸（累计完成 5/10/20 个不同挑战）/ `rg_cc_risk3` 合约接单 / `rg_cc_risk5` 合约顶配（自然终局风险 ≥3/≥5）。

**掉落稀有度权重**：掉「率」不变（普通打完一局 15% / 打穿主局 35% / 认输不掉），只调「掉哪一档」——`uncommon 占比 = 25% + difficulty × 8%`（封顶 65%）；`difficulty = stake_num + cc_risk`，挑战局按 `reward_pts` 档位折算（60→1 / 100→2 / 150→3）。**难度 0 = 25% 恰好是旧等权池（3 common + 1 uncommon）的 uncommon 份额，旧口径零漂移**；抽取仍全 seed 派生（两级：`itemdrop_rarity` 掷档、`itemdrop_pick` 档内等权），不保证必出稀有。

**纯净局 / 高难局标记**：纯净局 = 白赌注 + 无挑战 + 无合约 + 无道具（`state.pure`）；高难局 = 非纯净。终局战报：高难局带「高难局[赌注金·挑战·冲出大气层·道具]」标记 +「首通+N」（本局有首通入账）或「首通已领」（达成但 key 已领过），纯净局不带任何标记（不标 = 纯净，一眼可分）；`log_play` extra 增 `stake/challenge/pure`。

**state / 前端**：`state.rewards = [{key, pts, first}]`（本局达成的首通行，first=false = 重复通关只展示不发；空 = 没达成）、`state.pure`；挑战列表行与 `state.challenge` 带 `reward_pts`（开局页挑战卡「首通 +N」）；终局屏新增「首通奖励」行（key 转中文：赌注X / 挑战·名 / 合约 Lv.X，已领标注）与「纯净局」行；旧会话无 `rewards` 字段 = 兜空表，旧 chDefs 快照无 `reward_pts` = 兜 0（不发首通分）。

**验收（全绿）**：`python validate.py` / `python tests/rogue_tests.py`（**3097 PASS**，RW 组 9 测试覆盖数据分档/挑战首通 150+depth 目标/重复不发/未达成不发/认输不发/赌注红绿紫金首通与白色不发/组合局双首通/合约 Lv3·Lv4·Lv5+ 统一 key·depth<4·重复不发/成就 8 枚触发与边界/掉落权重难度 0=旧等权且率不变/旧档零漂移/前端静态检查）/ `python tests/scenario_tests.py`（141/141）/ `python regress.py --check`（211 条全对，**基线无需重存**——rogue 流程全是错误面，state 形状未进基线）/ `node tools/preview_conformance.js`（194/194）/ `node --check js/rogue.js`。

状态：**RW1 已落地**（2026-11-18）；后续调奖励数值改 `rogue_core.py` RW 常量段，挑战分档调 `data/rogue_challenges.json` 的 `reward_pts`；「铭牌/独立榜、纯净局排除 1e14 系成就」留后续拍板（埋点已备好）。

### 8.3 实施顺序建议（若用户拍板做完整版）

1. Voucher + 商店 Voucher 位（基础系统）
2. Standard/Buffoon 包 + Jumbo/Mega + 第二包位
3. 小丑批量补齐（先用 20 张闲置贴纸，再排新素材）+ The Soul/5 Legendary + 稀有度权重
4. Stake + 小丑贴纸 + 解锁曲线
5. Boss 终局/Ante 8、标签 24、剩余牌组、挑战牌组

> 完成 1–3 体感约到原版八成；4 是长线难度，5 是收集/挑战内容。以上是盘点结论，**不是已批准排期**。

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
| Blue Joker | $5 | 牌堆每剩 1 张 +2 筹码（2026-11-14 审计修正：初版误抄成每 2 张，见 ISSUES 审计条） |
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

> ✂ 9 张 + Fortune Teller 不入 v1，其余 **51 张全量入池**（§5 词表已含 growth / destroy / retrigger / chance / target / random 等机制位）。SSR 档（约 12–15 张）v2 从 wiki 拉 Uncommon/Rare 真实数值补齐，达成 75 张全覆盖。

## 附录 B · UI/交互规格（P0-3 回填，2026-11-13）

> 口径：**390×844 手机竖屏首要**（G6 冒烟视口），桌面共用同一 DOM（`.tbl` 定宽居中，不做分端布局）。前端纯渲染 + 动画编排，一切结算以服务端回包为准。改本附录 = 先改 §5/§0 相关冻结项并复跑 `tools/deck_sim.py`，不许临场加机制。

### B.1 数据读集（UI 对回包的最小依赖）

§5 已冻结路由与 breakdown 形状。本附录再冻结两件事（P2-1 按此下发；命名冲突就地改 UI 并同步本表）：

**state 读集**（`state` 只存紧凑局面，UI 只读以下字段）：

| 字段 | 形状 | 用途 |
|---|---|---|
| `token` | str | 会话句柄；localStorage 快照 `gq-rogue-live` 只存它 |
| `phase` | `"blind"\|"shop"\|"over"` | 三种界面分支 |
| `deck` | object | 本局牌组 `{id,name,desc,effect,param,color}`；旧会话默认普通牌组 |
| `ante` / `endless` / `blindNo` | int / bool / 0..2 | 「第 N 章 · 小盲注/大盲注/Boss 盲注」；`endless:true` 且 ante≥4 = 无尽层 |
| `blindName` | str | 上区盲注名（v1 Boss 无词条，只显示「Boss 盲注」） |
| `blindReq` | int | 血条满值（本关目标分） |
| `roundScore` | int | 本关已累计分（「当前分数」） |
| `money` | int | 现金 $ |
| `hands` / `discards` | int | 剩余出牌手数 / 弃牌次数（本关；牌组可改基础值） |
| `hand` | `[{r,s}...]` 基础 8 张起 | 手牌（Juggler 类 mod / 彩绘牌组可 >8） |
| `jokers` | 槽 ≤5（黑 +1 / 彩绘 -1 / 负片扩容，见 `jokerCap`）：**会话内 `[{uid,id,g:[growth现值]}]`，回包展开为 `{id,sticker,name,desc,growth显示?}`** | 小丑槽；growth 计数器实例私有（红队定稿），UI 可显示「先不说 ×7」 |
| `handLevels` | `{<type>:{chips,mult}}` 全 12 型（9 基础 + 五条/同花葫芦/同花五条；P1-1 实测 9 型，2026-11-15 补秘密牌型） | 牌型面板现值（含升级加成，服务端算好） |
| `deckLeft` | int | 牌堆剩余张数（显示用） |
| `depth` | int | 已达最深层数（与 `st_max rogue_best_depth` 同口径，终局显示） |
| `noPlay` | bool | 出牌限制死局提示：The Eye/Mouth/Psychic 且弃牌已用完、剩余手牌凑不出合法出牌时为 true（不把消耗品算进来；前端提示可改牌/认输） |
| `lastConsumable` | object/null | 上一张可复制的塔罗/星球定义（愚者 copy_last 只用于提示「复制上一张」；幻灵不记录；旧会话可能为 null） |

**shop 对象**（与 state 平级，§5 已有 `{state, shop?}` 形状）：`{jokers:[展开≤2], rerollCost, upgradeCost:{<type>:n}, cashout}`——`cashout` = 兑现总额（过关奖励 + 剩手×$1 + 利息，服务端算好一个数），UI 不拆不复算。

**回包唯一增补**：`play`（`blindCleared:true` 时）与 `shop`（cashout 时）回包加可选 `gain`（本次积分入账数，供 toastGrant；mines `d.gain` 同语义）。除此之外不碰 §5 已冻结形状。

**小丑牌面图** = `stickers/<sticker 两位补零>.webp`（`data/rogue_jokers.json` 的 `sticker` 字段即编号；`stickers/` 已在 app.py `STATIC_DIRS` 白名单，P2-4 的 `COPY_FILES` 照 §3 补 jokers.json）。

### B.2 竖屏三区布局（390×844 预算）

骨架：`<section id="view-rogue" class="view" hidden>` → view-head（`← 返回首页` + `view-label`）→ `<div class="panel" id="roguePanel">` → 开局页 / 一块 `.tbl.rg-tbl`（暗色牌桌母题，三区纵排；白牌落台面，全站唯一强对比白）。

```
┌──────────────────────────────────┐ view-head ≈50px
│ ← 返回首页           20 / rogue │
├──────────────────────────────────┤
│ 第2章 · 大盲注              $12  │ 上区 ≈150px
│ ▰▰▰▰▰▰▰▰▱▱▱   当前分数 1450     │  血条 6px + 目标分/大数字
│ 手 ●●●○  弃 ●●○  堆 31          │  meta 行
├──────────────────────────────────┤
│ [J][J][J][·][·]  小丑槽 5×56×72  │ 中区 ≈250px
│   已出牌（结算期）5×44×60        │  空闲时=牌型预览 chip
│   筹码 220    ×    倍率 4        │  计分 mono 22px
├──────────────────────────────────┤
│ [8][8][K][A][5][9][2][7]  44×62  │ 手牌区 ≈110px
│ [   出牌   ]  [  弃牌  ]  [排序] │ 按钮行 52px
└──────────────────────────────────┘
```

各区元素与尺寸（可用宽 390−24=366px）：

| 区 | 元素 | 尺寸/规格 |
|---|---|---|
| 上 | 盲注名 + 章号（13.5px） | 一行；Boss 关加 amber 描边 |
| 上 | 血条（roundScore/blindReq） | 高 6px 圆角，进度 <50% mint / <80% amber / 其余 red（语义同首页 days-strip 三档）；右端目标分 mono 12px |
| 上 | 当前分数 | mono 28px，rAF 滚动（B.4 A3/A4） |
| 上 | meta 行 | `$金钱`（amber）· `手 ●●●○` · `弃 ●●○` · `堆 N`；符号 12px、数字 mono |
| 中 | 小丑槽 | 5 槽横排，槽 56×72（sticker 44×44 + 名字 10px 单行省略），空槽虚线框；点卡弹效果气泡（name+desc 12.5px，点空白关闭） |
| 中 | 已出牌区 | 5 槽 44×60（.pcard 同款白卡），按手牌左→右序排列（与服务端算分序一致）；空闲+有选中 → 显示牌型预览 chip（牌型名 + 现值 chips×mult，⏳P2 客户端简化判定，结算以回包 `handType` 为准） |
| 中 | 计分行 | 「筹码 N × 倍率 M」mono 22px；筹码 sky 蓝、倍率 amber（xmult 触发后短暂转 red） |
| 下 | 手牌 | 8 张 = 8×44 + 7×2 = 366px 恰满一行；>8 张走横向滚动（R-23：禁 `justify-content:center`，两端 auto margin + 细暗滚动条惯例） |
| 下 | 出牌/弃牌大按钮 | `.btn.primary` / `.btn`，flex:1、min-height 52px；排序切换 `.btn.ghost small`（点数/花色，纯前端排序，不影响服务端） |

纵向预算 ≈ 50+150+250+110+52 + 边距 ≈ 700px < 844（手机地址栏收展余量充足）。桌面 ≥1024：`.tbl` 定宽 560px 居中、卡尺寸不变，零额外适配。终局/商店是同一 `.tbl` 内的面板替换，不开新视图。

### B.3 交互流程

1. **点选/再点取消**：tap 手牌卡 toggle `.sel`（`aria-pressed` + translateY(-12px) + sky 边框，照 `.mtile.hand.sel`）；上限 5 张，超限消息条提示（`composer-status` + roomStatus 惯例）。选牌纯前端零请求；再点已选卡即取消。出牌与弃牌共用同一选中集，按所点按钮分流。
2. **出牌确认**：`出牌`（未选或 hands=0 → disabled 灰面灰字，R-02）→ `RG.pending` 全按钮锁（liar 惯例）→ `POST /api/rogue/play {token,cards}` → 回包**权威先全量落 RG 内存**，显示按 B.4 队列释放：出牌卡落已出牌区 → 逐事件动画（after 值滚动）→ 手伤害 `score` 并入 `roundScore` → `state.hand` 换新牌、`hands`-1。`blindCleared:true` → 击破动效 → 900ms 后自动切商店面板（reduced-motion 直接切）；`over:true` → 终局结算卡。
3. **弃牌确认**：`弃牌`（未选或 discards=0 → disabled）→ `POST /api/rogue/discard` → 回包仅 state（无 breakdown）→ 弃牌卡淡出 ⏳P2 → 新手牌；一次可弃 1–5 张，消耗 1 次弃牌机会。
4. **商店**（`phase:"shop"`，面板替换 `.tbl` 主区）：
   - 顶部「兑现 $N →」（primary，`action:"cashout"`）= 领奖 + 离店进下一关；ante3 通关后的同一次点击触发无尽层。其下小字「含过关奖励 · 剩手 · 利息」。**cashout 是离开商店的唯一出口，不设独立「下一关」按钮**（§5 动作表只有 buy|upgrade|reroll|cashout）。
   - 商品 2 张小丑卡（64×88：sticker 48×48 + 名字 + `$cost`），卡上「买」≥44px（`action:"buy", arg:<joker id>`）；钱不够 / 槽满 5 → disabled + 提示「钱不够」/「小丑槽已满」（**v1 无卖卡**，词表无 sell 动作，不做卖价显示）。
   - 「升级牌型 $N」→ 展开 8 牌型行（牌型名 + 现值 chips×mult + 「每级 +10 筹码 +1 倍率」+ 价格），点行 `action:"upgrade", arg:<type>` → 回包刷新 handLevels / upgradeCost；$6 起每级 +$2（§0 冻结，服务端算好下发）。
   - 「重掷 $N」（`action:"reroll"`）→ shop.jokers 重生成；**补充包不刷新**（Balatro 同款，避免同一家店无限刷幻灵包）；$5 起每次 +$1、换店重置（§0），按钮文案随回包 rerollCost 更新。
5. **断线恢复**：进视图 `renderRogue()` → localStorage `gq-rogue-live` 有 token → `GET /api/rogue/state?token=…` **一次性**拉取 → 按 phase 分支整卡重建（数字直接终值，不播动画）；失败/过期 → 清快照回开局页。局中每次回包后重写快照。切走视图/切后台不发任何请求（见 B.7 第 1 条）。
6. **开局页**（无局）：标题 + 一句话玩法 + `<details>` 折叠规则（牌型表 / 抽 8 出 4 弃 3 / 经济与利息 / 无尽层，liar-rules 惯例）+「开局 →」`POST /api/rogue/new`。匿名请求按 REG_ONLY_POSTS 口径 403 → 消息条提示先注册。
7. **终局与无尽层**：`over:true` → `.solo-result` 结算卡（GAME OVER + 最深抵达 `depth` + 本局积分提示 + 「再来一局」（POST new）+ 回首页），清快照。三章通关：ante3 Boss 清后的商店点 cashout → 回包 `endless:true, ante:4` + `gain`（+25 一次性）→ 「三章通关 · 无尽层基数 ×2.5」横幅 → 第 4 章盲注（UI 与正篇同构，仅章号 ≥4 + 无尽标记）。

### B.4 动效清单（逐条绑 breakdown）

纪律：全部 CSS transform/keyframes + JS rAF 计数，零库；一律包 `prefers-reduced-motion:no-preference`（reduce 时数字直跳终值、无位移，照 `mnReduce()` 惯例）；队列用 mines `MN_FX` 同款「gen 计数作废」机制（重建/切视图/新回包作废在途动画）。播放顺序 = §5 冻结算分顺序（breakdown 数组即序）：hand → card 左→右 → joker 左→右 → held。

| # | 触发 | 动效 | 实现手段 | 级 |
|---|---|---|---|---|
| A1 | play/discard 请求中 | 全按钮 pending 锁 | `RG.pending` + disabled | **P0** |
| A2 | breakdown 队列 | 事件按序步进 ≈220ms，期间锁输入 | JS 定时队列（gen 作废） | **P0** |
| A3 | 每事件 `after:{chips,mult}` | 筹码/倍率数字 rAF 滚动到 after 值 | rAF 计数器（≈200ms） | **P0** |
| A4 | 手伤害 `score` | 已出牌区「+N」大飘字 → roundScore 滚动 | CSS 飘字 + rAF | **P0** |
| A5 | `kind:"hand"` | 牌型名 chip 点亮（amber 脉冲 600ms） | CSS keyframes | **P0** |
| A6 | `kind:"card"`（chips） | ref 定位出牌区卡：卡面 pop（scale 1→1.12→1，150ms）+ 蓝「+N」飘字上浮消散 | CSS transform + 飘字元素 | P1 |
| A7 | `kind:"joker"` chips/mult | ref 定位小丑槽格：glow 亮起 + 红「+N 倍」飘字 + 倍率数字弹跳变色 | CSS transform + rAF | P1 |
| A8 | `kind:"joker"` xmult | 倍率数字大弹跳（scale→1.5）amber→red + 金「×N」飘字 | CSS transform + rAF | P1 |
| A9 | `kind:"held"` | ref 定位手牌区牌：亮起 + 飘字（**2026-11-14 修订：retrigger 复跑事件归 `kind:"card"` ref=出牌下标，见 §5 定稿；A9 现仅指 Shoot the Moon / Raised Fist 类 held 直接触发**） | 同 A6 | P1 |
| A10 | `ref` 定位失败兜底 | 退化为计分行整体脉冲，不中断队列 | CSS | P1 |
| A11 | `blindCleared:true`（回包级） | 血条满格闪白 → 牌桌震屏（复用 `mnShake`）+「盲注击破」横幅 + `gain` toastGrant | CSS keyframes | P1 |
| A12 | `state.money` 变化 | $ 数字滚动 + 「+$N」飘字 | rAF + 飘字 | P1 |
| A13 | `over:true` | 牌桌降饱和（filter grayscale）+ 结算卡 fadeUp（复用 solo-result） | CSS filter | P1 |
| A14 | 三章通关 cashout | 金色「三章通关」横幅 +「无尽层 基数 ×2.5」提示条 | CSS 横幅 | P1 |
| A15 | 顿帧 hitstop | xmult ≥2 或倍率单跳 ≥×10：该事件步进 220→450ms + 桌面 1px 抖动 | 队列插延迟 + transform | P2 |
| A16 | 补牌 | `state.hand` 新牌依次翻入（stagger 40ms fadeUp） | CSS | P2 |
| A17 | 商店入场 | 面板 fadeUp + 商品卡 stagger 60ms | CSS | P2 |
| A18 | 牌型预览 chip | 选中 ≥1 张显示「疑似牌型 + 现值」 | 客户端简化判定（非权威） | P2 |
| A19 | 音效 | 出牌 / 暴击（xmult）/ 爆杀（击破）三档 | core.js AudioContext 振荡器 | P2 |
| A20 | 封面 | view-rogue 页首 `.cv`（cover.js C 表加一条，hue ≈160 对齐新卡） | cover.js 纯展示 | P2 |

P0 集合 = A1–A5：缺了它们「在算什么、算到多少」不可读；§6 停损第 2 条砍动效时砍 A6–A20，A1–A5 保留。

`ref` 语义（UI 侧解释，P1-1 出包时对齐）：`card/held` = 出牌序列 0 起下标（held 指向手牌区剩余牌）；`joker` = 小丑槽槽位下标；`hand` = 牌型 type 串。取不到元素走 A10。

### B.5 手机特例（390 宽）

- **无 hover**：一切态走 class（`.sel/.on/:disabled`）+ `:active` 轻反馈；小丑说明 = 点按气泡，不是 hover tooltip；不做任何只有 hover 才能触达的功能。
- **触控目标 ≥44px**：手牌卡 44px 宽、主按钮 52px、小丑槽卡 56px、商店卡 64px、牌型升级行 44px——全表无一低于 44；不引入长按手势（rogue 无插旗类次操作，别抄扫雷的长按）。
- **局内零轮询**：不轮询 `/api/state`，每次 POST 回包即最新（P3-5 冻结口径）；唯一 GET = 进视图恢复时一次。切后台回来不自动拉，下一次操作回包自会纠偏；回包 token 与本地不符时整包丢弃（liar 守卫惯例）。
- **牌面可读性**：rank 16px / 花色符号 11px（44px 卡实测下限）；小丑名槽内 10px → 气泡/商店 12.5px；计分数字 mono 22–28px。花色只显示 ♠♥♣♦ 符号（♥♦ 红、♠♣ 黑），「摸鱼/电动/复读/下班」梗名只在开局规则说明里提（s 仅影响触发，无界面语义）。
- **单手可达**：主行动（出牌/弃牌/兑现）全部落在屏幕下 1/3；血条与分数在上区但无需点击。

### B.6 首页入口卡（按 BRIEF 2026-11-12 v3.1 四步规程）

- **位置**：`#grp-solo`（单人刷榜）末位、扫雷之后——单人组第 6 张 / 全页第 10 张。
- **HTML**：`<button class="module" data-go="rogue"><span class="module-no">19 / ROGUE</span><span class="module-title">肉鸽牌局</span><span class="module-desc">抽 8 出 4，攒小丑打出爆炸分</span><span class="module-arrow">→</span></button>`（不写内联 `--accent`，v3 光谱接管）。文案备选：「扑克牌型肉鸽，打穿三章再进无尽」。
- **先数清现状**：全页 18 张 = 日常 4 / 单人 5 / 联机 9；梯子 `.mod-grid > .module:nth-child(2..9)` 已覆盖 `--i:1..8`，即最大组（联机 9 张）。
- **结论：nth-child 梯子无需延长**——新卡在单人组第 6 位，`nth-child(6)` 已存在（`--i:5`）；加卡后最大组仍是联机 9 张，梯子保持到第 9 格即可（将来任何组超 9 张才续补）。真正要做的是规程第②步：
  1. N=19 → step = 360/19 ≈ **18.947°**：CSS 两处 20 替换——`--hue` 公式的 `var(--i) * 20` 与 `::before` 渐变的 `+ 20deg`，统一改 18.947；
  2. 三组 `--h0` 链式重推（下一组 = 上一组 h0 + 组卡数 × step）：`#grp-daily` 350（锚点不动）→ `#grp-solo` **65.8** → `#grp-room` **179.5**；末张（联机第 9）179.5 + 8×18.947 ≈ 331.1，+step ≈ 350 绕回首张闭合。新卡色相 ≈ **160°**（青绿带尾部，cover.js 若做封面取同值）。
  3. 规程第④步：headless 验证 19 色互异 + 步长恒定 + 末张闭合；顺手把 index.html 光谱注释块的「18 张」记述更新为 19。
- **boot.js 接线**（P3-3，红线内）：`import { renderRogue } from './rogue.js'` 一行 + showView 一分支；**另需 `js/store.js` 的 `S.VIEWS` 白名单加 `'rogue'` 一行**（否则 showView 的 `S.VIEWS.forEach` 不会 unhid panel——红线「store.js 尽量不碰」的必要例外，见 B.7）。rogue 无轮询，showView 第③步**不需要**加 Stop 行。`modCount` 由 boot.js 自动计数（querySelectorAll('.module')），无需手改。view-label 用 `20 / rogue`（19 已被 liar 占用）。

### B.7 与现有惯例的显式偏离（P2/P3 施工前必读）

1. **soloAbandon 不加 rogue**：chimp/num/seq 离开视图即收工结算、mines 让 TTL 自清；rogue 局是可持续恢复的（服务端 TTL 3h），离开视图**不发任何请求**，token 留 localStorage 靠 `GET /api/rogue/state` 接回。boot.js 接线时别顺手加进 soloAbandon。
2. **store.js 必须加一行**：`S.VIEWS` 白名单加 `'rogue'`，否则视图切换失灵；红线「尽量不碰」在此例外，一行即止。
3. **`gain` 字段为本附录新增**：play（`blindCleared:true` 时）/ shop（cashout 时）回包可选 `gain`，供积分 toast；除此之外不碰 §5 已冻结形状。
4. **cashout 兼任「离店 → 下一关 / 进无尽层」**：§5 动作表没有独立 next-round 动作，cashout 是商店唯一出口；P2-1 实现时把「发奖 + 推进盲注（含 ante3 → 无尽层切换 + 通关 +25）」都挂在 cashout 之后。
5. **无卖卡**：Balatro 可卖小丑，v1 词表无 sell 动作；UI 槽满只禁用购买并提示，不做卖价（附录 A 依赖卖价的卡已 ✂，自洽）。
6. **手牌尺寸不复用 ddz 的 `--ddzw/ddzh` fit**：8×44px 是 rogue 自己的紧凑规格（`.rg-card` 或 `.pcard` 尺寸覆盖），390 宽恰好一行；>8 张走 R-23 横滚。

## 附录 C · 数值标定记录（P1-4 回填，2026-11-14）

> 工具：`tools/deck_sim.py`（P1-3）。玩家为贪心 bot：出牌全 1–5 张组合廉价估计剪 top10 后引擎精确分；弃牌在「最佳手分 < ⌈剩余需求÷剩余手数⌉」时弃非最佳组合的低权重牌；商店「钱 > 2×件价格才买、买快速强度评估最大者、钱充裕才重掷」。bot 弱于真人（尤其 ante1 钓鱼），通过率按**下界**参考。
> 口径：**通关** = 打完该章 3 关（depth≥4/7/10）；**到达** = 至少打到该章关尾 Boss（depth≥3/6/9，含败北）。任务目标 85/55/30 两口径都算账。
> **⚠ 2026-11-14 P7-0 断代**：本附录 C.1–C.3 的数字写于 Blue Joker 修正（恢复「每剩 1 张 +2」原值，见 ISSUES 审计条）、P6.5 商店经济流重构（过关即入账，cashout 只推进）与 P7-2 Boss 词条落地之前，**只作迭代过程存档，不再反映现状**；旧表见 git 历史。现状基线以 **C.4 重标定表** 为准。

### C.1 迭代记录

粗扫（300 局，仅通关口径；reach 列当时未记录）：

| 乘数 | 通关 % | 备注 |
|---|---|---|
| 1.0 | 47.0/34.0/28.7 | 真实值口径，ch1 卡死 |
| 0.8 | 70.3/56.7/51.0 | |
| 0.7 | 77.3/63.7/58.7 | |
| 0.6 | 86.0/76.0/72.0 | ch1 命中但 ch2/ch3 全超 |
| 0.5 | 94.0/90.3/86.7 | 全难度失效 |

细扫（1000 局/档，seed0=20261114；列：通关 / 到达 / 选取率最高÷均值 / 伤害中位 A1·A2·A3 / 单关收入 / 局时长 / 破产率）：

| 乘数 | 通关 % | 到达 % | 选取率 | 伤害中位 | 收入 | 分钟 | 破产 |
|---|---|---|---|---|---|---|---|
| 1.00 | 47.5/32.2/28.3 | 73.4/33.1/30.4 | 2.42 | 116/440/1580 | $7.6 | 5.3 | 18.7% |
| 0.90 | 57.7/42.9/38.3 | 80.5/43.8/40.1 | 2.44 | 116/420/1558 | $8.0 | 6.1 | 13.7% |
| 0.85 | 64.2/49.3/45.2 | 84.4/50.8/47.2 | 2.40 | 112/414/1548 | $8.2 | 6.6 | 12.4% |
| **0.80** | **69.4/54.0/49.4** | **87.4/56.0/52.3** | 2.35 | 112/378/1476 | $8.3 | 7.0 | 13.1% |
| 0.75 | 73.1/58.5/54.2 | 89.2/60.4/56.1 | 2.43 | 112/368/1476 | $8.5 | 7.3 | 11.0% |
| 0.70 | 76.9/63.2/58.0 | 92.0/65.2/60.2 | 2.29 | 108/372/1380 | $8.7 | 7.6 | 10.2% |

终验（10000 局 @0.8，645s）：通关 69.2/53.3/48.8，到达 86.4/55.2/51.1，平均深度 8.19 关，选取率 2.42（零买入 0/51），收入 $8.29，时长 7.0 分钟（20.9 手/局），破产率 13.8%。

### C.2 最终结论

**推荐乘数 BLIND_MULT = 0.8**（0.8 乘 9 关全为整洁整数：240/360/480、640/960/1280、1600/2400/3200，无尽层 4000/6000/8000）。两口径对照目标：

- 到达口径 87/56/52：ch1/ch2 与 85/55 几乎重合（偏差 +2/+1）；
- 通关口径 69/54/49：ch2 命中 55，ch1 差 16；
- **ch3 两口径都压不到 30**（49～52）：结构性偏差，见 C.3。

**已落地（2026-11-14 主 agent 拍板）：`BLIND_MULT = 0.8`，测试按下列清单同批同步，178 全绿 + sim 300 局复现 reach 87.7/58.7/55.3。** 落地 0.8 除改一行常量外**必须同批同步 tests/rogue_tests.py**（子 agent 红线不碰测试，清单如下，已实测验证）：

1. `mk()` 默认补 `blindReq=10**9` 隔离——否则 ante1 目标分变 240，黄金向量高分手（如 runner 第 1 手 240 分）会误击破进商店，套件在 `growth/runner 第2手` 抛「当前不在盲注阶段」**中止**（不是个位 FAIL，是 ~140 条跑不到）；
2. `t_endless` 三处黄金值：9 关 → `[240,360,480,640,960,1280,1600,2400,3200]`；ante4 → `[4000,6000,8000]`；`blind_req(5,1)` → `15000`；
3. `t_endless` 尾部流程断言 `(4, True, 10, 5000)` → `(4, True, 10, 4000)`。

若主 agent 决定不落地、维持 1.0：按 §6 第 1 条预授权，下一步是裁池/降级讨论；sim 数据（ch1 通关仅 47%、伤害中位 116 vs 目标 300）说明 1.0 对真实玩家也偏难，**不建议**。

### C.3 数值异常与遗留

1. **第三章条件通过率结构性偏高**：0.8 档 ch3|前置 ≈ 91%。bot 单手伤害每章 ×3.5（升级+小丑滚雪球），盲注曲线每章只 ×2.5，越往后越富余。单一全局乘数数学上无法同时命中 85/55/30（ch1=85 时 ch3 必在 65+；ch3=30 时 ch1 掉到 ~35）。要压 ch3 只能：按章乘数（动引擎，超本轮红线）、或砍后期乘区卡、或接受 ch3 偏松。§5 停损预案的砍 `rg_hanging_chad` 不触发（前提「Ante2/3 通过率 >95%」不满足）。
2. **选取率最高/均值 2.35～2.49 > 目标 2**：头部是 `rg_joker`（$2 万金油，4.7%）、`rg_cavendish`（×3）、`rg_jolly`（$3 对子件）——bot 按强度/价格贪心必买便宜强卡，属策略特征而非池子失衡（10000 局 51 张零买入仅 0 张）。要压 <2 得动商店权重/定价，超出本轮范围，建议接受并持续观测。
3. **经济无预警**：单关收入 $7.6–8.7，远低于 $25 红队预警线；重掷/买卡后余款利息封顶 $5，滚雪球通道关闭（P0-2 预判成立且实际比「务实 $20–30」更紧）。
4. **无尽层乘区**：Ante4+ 单手伤害 max 21.0 万–25.6 万（双 Cavendish ×3×3 + Hanging Chad 复跑连乘），与红队「乘区封顶 ×24 与原版同级」结论一致，未见指数失控。
5. 破产率（商店时钱<重掷价且上关 0 手余量险胜）13–20%，随难度降低而降，1.0 档偏危。
6. 复现：`python tools/deck_sim.py --quick`（1000 局 ≈65s）/ `--full`（10000 局 ≈11min）/ `--mult X`（临时覆盖乘数，不改引擎）；末行 `CALIB` 即迭代记录行。

### C.4 P7-0 重标定（2026-11-14，Blue Joker 修正后重标定，旧表见 git 历史）

> 断代四因（都发生在 C.1–C.3 拍板之后）：① Blue Joker 恢复原值（每剩 1 张 +2，初版误抄每 2 张）；② P6.5 经济流重构（过关即入账，`_settle_blind` 在清关时进钱、cashout 只推进——deck_sim 的 income/crisis 口径随之修复：单关收入 = 进店 money − 过关前快照，crisis 减去 lastGain 还原过关前口径）；③ bot 进店时已见过关入账，购买更敢下手（比 C.1 的 bot 略强）；④ P7-2 Boss 词条（commit `7f604d4`，Boss 关挂词条）。
> 参数：**600 局/档 × 9 档**（0.60~1.00 步 0.05），seed0=20261114；`--noboss` = Boss 词条落地前口径（引擎无池），默认 = 落地后（正式基线）。分界 commit：`5a768db`（前）/ `7f604d4`（后）。
> 列：乘数 | 通关 % | 到达 % | 选取率最高/均值 | 伤害中位 A1·A2·A3 | 单关收入 | 分钟 | 破产率。

**表 1 · Boss 词条落地前**（`--noboss`，等价 P7-2 之前引擎）：

| 乘数 | 通关 % | 到达 % | 选取率 | 伤害中位 | 收入 | 分钟 | 破产 |
|---|---|---|---|---|---|---|---|
| 1.00 | 70.3/64.0/57.2 | 78.7/64.5/61.0 | 2.40 | 124/730/1712 | $8.8 | 7.0 | 20.0% |
| 0.95 | 72.3/66.2/60.0 | 80.0/66.3/63.2 | 2.53 | 124/728/1728 | $8.9 | 7.2 | 16.5% |
| 0.90 | 77.7/69.3/63.3 | 84.8/70.2/67.2 | 2.44 | 124/696/1728 | $9.1 | 7.5 | 14.7% |
| 0.85 | 80.5/73.2/68.3 | 87.7/75.0/71.2 | 2.32 | 124/704/1710 | $9.1 | 7.8 | 14.2% |
| **0.80** | **83.5/76.8/73.2** | **89.5/78.2/75.5** | 2.39 | 120/660/1656 | $9.3 | 8.0 | 13.7% |
| 0.75 | 85.0/78.8/74.3 | 90.5/79.5/76.3 | 2.29 | 120/672/1610 | $9.3 | 8.1 | 11.8% |
| 0.70 | 88.2/82.3/79.0 | 93.0/83.8/80.8 | 2.40 | 120/660/1576 | $9.5 | 8.4 | 11.5% |
| 0.65 | 90.2/86.8/83.0 | 93.3/87.8/85.3 | 2.27 | 120/700/1536 | $9.5 | 8.7 | 10.2% |
| 0.60 | 93.0/90.5/86.7 | 95.5/91.5/89.2 | 2.28 | 120/740/1584 | $9.7 | 8.9 | 10.5% |

**表 2 · Boss 词条落地后（正式基线，玩家实际面对的难度）**：

| 乘数 | 通关 % | 到达 % | 选取率 | 伤害中位 | 收入 | 分钟 | 破产 |
|---|---|---|---|---|---|---|---|
| 1.00 | 58.8/52.2/42.5 | 78.7/54.7/50.7 | 2.38 | 120/770/1700 | $8.2 | 5.9 | 21.0% |
| 0.95 | 62.3/55.0/44.8 | 80.0/57.5/53.2 | 2.41 | 120/754/1680 | $8.3 | 6.1 | 18.0% |
| 0.90 | 67.8/59.7/49.7 | 84.8/62.3/58.5 | 2.36 | 124/748/1660 | $8.4 | 6.4 | 16.3% |
| 0.85 | 70.0/62.5/52.5 | 87.7/65.7/60.7 | 2.30 | 120/720/1665 | $8.5 | 6.6 | 15.3% |
| **0.80（现行）** | **73.2/65.3/55.0** | **89.5/69.7/63.5** | 2.46 | 120/688/1575 | $8.7 | 6.8 | 14.3% |
| 0.75 | 75.8/68.3/59.5 | 90.5/71.3/67.0 | 2.31 | 120/700/1560 | $8.8 | 7.0 | 12.7% |
| 0.70 | 80.5/72.8/64.8 | 93.0/76.3/71.8 | 2.46 | 120/700/1560 | $8.9 | 7.3 | 12.8% |
| 0.65 | 83.3/77.0/69.2 | 93.3/80.8/75.7 | 2.39 | 118/696/1548 | $9.0 | 7.5 | 11.3% |
| 0.60 | 87.2/81.7/75.3 | 95.5/84.7/80.2 | 2.42 | 116/720/1600 | $9.2 | 7.7 | 11.8% |

**C.4 读数（建议，不拍板）**：

1. **Boss 词条把 ch3 首次压进「半数失败」区间**：0.8 档 ch3 通关 55.0%（Boss 前 73.2）——C.3 的「ch3 结构性偏高」被 Boss 词条部分修正，方向与 P7-2「定向反制」预期一致。
2. **原目标 85/55/30 单旋钮仍不可达**：0.65 档通关 83.3/77.0/69.2 最贴 ch1=85，但 ch3 仍 69；1.0 档 ch3 42.5 时 ch1 只剩 58.8。梯度差（bot 强度每章 ×3.5 vs 盲注 ×2.5）比 Boss 词条更根本，压平要靠按章乘数或后期乘区削卡，超本轮红线。
3. **现行 0.8 档保持不动是合理 default**：Boss 后通关 73.2/65.3/55.0、到达 89.5/69.7/63.5；ch1 通关偏低（73 vs 目标 85）但 bot 是下界玩家，真人明显高于 bot；是否微调 0.75~0.85 留 P7 全部落地后按附录 E 曲线复测再拍。
4. 经济与选取率结论不变：单关收入 $8.2–9.7（红线 $25 内）、选取率 2.3–2.5（bot 贪心特征，C.3-2）、破产率 Boss 后整体 +1~3pp（Boss 关多打钱少）。

---

## 附录 E · P7-0 数学解算（2026-11-14，`tools/rogue_math.py` 生成；**P7 内容落地后需重跑**）

> 用户拍板口径：「小丑牌 16 关、顶配 8.6e20——我们也要从数学上解出最高值与概率，反推关卡与 Boss 数量，打穿进无尽」。
> 生成参数：BLIND_MULT=0.80、seed0=20261114、bot=deck_sim 贪心（下界玩家）、Boss 词条生效（P7-2 后口径）、curve 2000 局。
> 复现：`python tools/rogue_math.py --maxhand --curve --advice --runs 2000`。

### E.1 单手理论最高分（闭式，引擎对拍全部 OK）

池：51 张里排除 10 张纯经济卡（不参与乘区）→ 41 张参与枚举，5 槽无放回（P7-6 口径）。
冠军构型恒为：**同花顺 10-K-A 同花，首计分=J；5 槽 = Cavendish ×3 / Hanging Chad / Photograph / Scary Face / Smiley Face**（Chad 复跑 3 次 × 照片乘区 2³）。

| 牌型等级 L | 单手最高分 | 支撑资金（小丑+升级） | 引擎对拍 |
|---|---|---|---|
| L=0 | **138,672** | ~$21 | OK |
| L=10 | 282,912 | ~$171 | OK |
| L=20 | 475,152 | ~$521 | OK |
| L=50 | 1,339,872 | ~$2,771 | OK |

闭式曲线：`score(L) = (321 + 10L) × (((8 + L)·8 + 70 + 10) · 3)`（chips 随 L 线性、倍率随 L 线性 → 总分随 L 二次增长；乘区封顶 ×24 未破）。

**读数**：
1. 单手上限远高于当前主局曲线（L=0 就 13.8 万 vs 第 9 关 blindReq 3200）——**限制玩家的不是数学上限，是凑齐这套组合的方差**（5 张同花顺 + 4 张指定小丑 + 升级资金）；
2. 达到上限需要「出牌同花顺 + 手留 3 张 Q（Scary/Smiley/照片位）+ Cavendish 不自毁 + 高等级」同时成立——实战概率极低，这正是无尽层的天花板所在；
3. 关卡曲线设计应以 **E.2 的生存曲线**为准，而非单手理论值。

### E.2 无尽生存曲线（2000 局，Boss 词条后口径）

| 深度 n | 到达 n% | 打穿 n% | 本关条件通过率 |
|---|---|---|---|
| 9 | 64.8 | 56.6 | 87.4% |
| 10 | 56.6 | 53.6 | 94.7% |
| 11 | 53.6 | 45.8 | 85.4% |
| 12 | 45.8 | 27.8 | 60.6% |
| 13 | 27.8 | 21.9 | 78.7% |
| 14 | 21.9 | 11.9 | 54.5% |
| 15 | 11.9 | 3.2 | 26.9% |
| 16 | 3.2 | 1.7 | 53.1% |
| 17 | 1.7 | 0.6 | 32.4% |
| 18 | 0.6 | 0.1 | 9.1% |
| ≥20 | 0.1 | 0.0 | — |

**阈值：打穿概率降到 20% ~ depth 13.2；5% ~ 14.8；1% ~ 16.6**（主局 9 关 = depth 1-9，depth≥10 起无尽 ante4+）。

### E.3 主局关数建议（只出依据，拍板权在用户）

1. **主局维持 9 关/3 章**：bot 末关（第 9 关）条件通过率 86% → 优秀真人构筑大概率 >50%，**偏松**。但 P7-1 跳关（跳过少打关、拿标签补强）与 P7-2 Boss 词条已把 ch3 通关压到 55%——建议等 P7 全部内容落地后按本表复测，再决定是否拉长到 **12 关/4 章**（拉长后主局末关约落在 depth 12 的 60.6% 条件通过率，更接近「优秀构筑 20~40% band」的边）。
2. **无尽衔接维持 ante4（第 10 关）起步**：与 20% 阈值 depth 13.2 之间还有 4~5 关的上升体验，衔接无空档。
3. **Boss 词条池 10（P7-2 v1）够用**：主局每局遇 3 个 Boss，exhaustion 轮换下约 3.3 局一轮换、同局 3 连抽必不重复；若无尽长跑成为主流（20+ Boss/局），建议扩到 15+ 再评估。
4. **BLIND_MULT 0.80 暂不动**：见附录 C.4 读数 3；P7-3/4/5（消耗品/增强蜡封/幻灵）会抬高玩家上限，落地后按本附录重跑再定。

### E.4 与「小丑牌 16 关/8.6e20」的对照

Balatro 的 8.6e20 来自 16 ante × 每 ante ×2.5 的盲注曲线叠加 150+ 卡池的极限叠乘；我们的池 51 张（v1）、乘区封顶 ×24、单手上限 13.8 万（L=0）——按当前内容体量，**主局 9 关 + 无尽到 ~17 层**是数学与体量匹配的区间；若 v2 把 SSR/消耗品/增强全部落地（P7 后），单手上限与生存深度都会显著抬高，届时重跑本附录再拍「主局关数」。

### E.5 P7 全内容后复测（2026-11-15，P7-5/P7-6 落地后）

> 复测口径：BLIND_MULT=0.80、2000 局、Boss 词条+标签+消耗品+增强/版本/蜡封+无放回池全部生效。
> **注意：bot 不会用标签/消耗品/幻灵**（只买小丑+升级），所以以下是「不用新系统」的下界玩家曲线，真人明显更高。

| 指标 | P7-4 前（E.2） | **P7 全内容后** | 变化 |
|---|---|---|---|
| 20% 生存阈值 | depth 13.2 | **depth 13.4** | +0.2 |
| 5% / 1% 阈值 | 14.8 / 16.6 | **14.8 / 16.6** | 不变 |
| 三章通关（bot） | 73.2/65.3/55.0 | **74.6/67.6/60.1** | +1.4/+2.3/+5.1 |
| 主局末关条件通过率 | 86% | **90%** | +4pp |

**读数（供拍板，不拍板）**：
1. **主局 9 关/3 章对 bot 偏松、对真人更松**（bot 末关 90%，且 bot 不用新系统）——「优秀构筑 20~40% band」要到 depth 12（bot 口径）。若想让主局有终点感，**12 关/4 章**是数据支持的选项；但考虑群友 10-18 人休闲向、以及 P7 系统还在磨合期，**建议先维持 9 关**，用真实对局数据（plays.db 深度分布）跑两周再定。
2. 无尽层曲线基本没动（13.4/14.8/16.6）——增强/版本抬高了上限，但 Boss 词条+无放回池也压了方差，两股力量大致抵消。
3. 下一轮标定建议：等真人数据积累后，把 `deck_sim` 的 bot 升级为「会用标签/消耗品」的强 bot，否则主局通过率会持续被低估。
