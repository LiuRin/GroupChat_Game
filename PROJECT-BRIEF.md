# PROJECT-BRIEF · group-quiz

> 跨工具共享的**结论层**。任何 AI 开工前读序：`~/AGENTS.md`（机器级）→ `AGENTS.md`（项目级**规则层**，2026-11-12 起）→ **本文件**（项目级结论层）→ 各自私有记忆。
> 只写结论，不写过程。新结论追加时带日期 + 来源。
> 更新：2026-11-13（项目迁入 `D:\project\4python\group_quiz`，同期建立 docs 体系）

## 项目是什么

给 QQ 群**「上班之后记得来聊天」(907793802)** 做的互动网页，给群友玩。

纯 Python 标准库服务端（`app.py`，`ThreadingHTTPServer` + `state.json` + 全局 `LOCK`，**零第三方依赖**）+ 单文件前端（`index.html`，原生 JS）。
功能：群味小测（18 题 / 8 张群友特征卡）+ 群史认证彩蛋 + 五子棋 + 手速对决 + 谁是卧底 + 你画我猜 + 表情包图鉴与抽卡 + 积分 + 账号体系 + 战报与段位。

## 关键路径

| 东西 | 路径 |
|---|---|
| 项目根 | `D:\project\4python\group_quiz`（2026-11-05 从 WorkBuddy 工作区迁入） |
| 服务端 | `app.py`（约 2230 行，单文件） |
| 前端 | `index.html`（约 2190 行，单文件） |
| 运行时状态 | `state.json`（不进 git，含密码哈希与座位 token） |
| 题库 / 词库 | `data/*.json` |
| 文档 | `docs/`，入口 `docs/INDEX.md`，规矩 `docs/RULES.md` |
| 进度与问题跟踪（唯一权威） | `docs/ISSUES.md`（2026-11-05 建；2026-11-06 与 ROADMAP 合并为单文件；**2026-11-07 大扫除：1321→200 行量级（后随批次规格补记回升，行数以文件为准），做完的删正文、只留「编号→一句话→文件:行」归档索引**，九节结构见文件顶部说明；`docs/ROADMAP.md` 已删除，旧引用一律指 ISSUES.md） |
| 原始资料 | `资料/`（125MB，不进 git）：聊天记录导出、38 张原始表情包、13 张截图 |

启动：`python app.py`（默认 `127.0.0.1:8787`）；进站口令 `?k=<ACCESS_CODE>`，权威定义在 `gq/auth.py`（当前值 `gq-59782950608fc70f`，与 `start.cmd` 两处同步，**部署前必须换**；历史值 `shangban-2026` 已于 2026-11-05 上线时更换，旧文档若仍写它即为漂移）。

## 已验证结论

| 日期 | 结论 | 来源 |
|---|---|---|
| 2026-11-17 | **排干式发布（drain）落地**：维护开关加两档——`entry`（默认：只拦进入/开新局，进行中局可打完）与 `--hard`（整局全拦，紧急止血）；`ops.py active` 只读列出未结束的局/会话（房间 + 肉鸽/人机会话），用于「开 entry → 等局结束 → 部署重启 → off」。旧 flags 条目无 `mode` 按 `hard`（安全默认）。验收：flags_tests 28→35（D1–D7：entry 下新局 503 / 进行中 state 200 / 局内动作非 503 / `--hard` 全拦 / off 恢复 / active 列出）、hot_reload 21、state_compat 29、scenario 141、regress 204 零漂移、validate 全绿 | 本次会话实测 |
| 2026-11-17 | **运维四批验收并收尾（ZCode 施工，主会话独立复核）**：data 热加载（`d864002`）/ 长局会话载入兼容契约（`f4f7139`）/ 部署脚本 pack+deploy（`6bbe0f0`）/ 维护开关在线化 `data/flags.json`（`39e1153`）。独立复跑：regress 204 零漂移、scenario 141、rogue 1109、gomokuai 62、stocks2 14、hot_reload 20→21、state_compat 29、flags 28、validate 全绿、AST 7 文件。**复核后补修**：① `flags_tests` 子进程 `text=True` 补 `encoding=utf-8`（中文 Windows 下 GBK 解码致 3 条假失败）；② `questions.json` 热加载补「旧题必须是新题库前缀」顺序校验（原实现只拦删题，重排会错位）并加 b3 断言；③ OPS/RULES/INDEX 三处文档同步（maint 不再停服、热加载契约、tools 登记）。**遗留**：`deploy.sh` 未在服务器实跑（首跑建议测试服彩排）；`/api/quiz/done` 仍校验答案数=当前题数，加题时进行中的小测交卷会 400（低峰加题或后续做宽容，属产品取舍） | 本次会话独立复跑门禁 |
| 2026-11-17 | **肉鸽挑战牌组框架落地（C1，分支 `rogue-full`，已并入 main）**：`data/rogue_challenges.json` 数据驱动（deck/stake/start/rules/goal 词表，见 `rogue_core.py`「Challenge 挑战牌组」段）——后续新增/调整挑战只改数据文件。4 个样例：cruelty / five_card_draw / blast_off 照 balatrowiki.org Challenges 原表可表达部分 + long_night 本站样例（force_boss/禁跳关/禁同花/第 12 层目标）。规则修饰：加算链（手/弃/起手/槽/起始金/重掷价）、blind_reward 覆盖（挑战压过赌注）、interest_cap 层层取 min、禁牌型（出牌拒绝 + 死局提示计入）、禁小丑/禁信物（池单点过滤）、强制 Boss（重骰关闭）、禁跳/卖/掷；目标三型（打穿三章/到达层数/单手分）纯派生不写会话。开局 `new {challenge}` + `challenges` 列表接口 + 前端挑战入口卡（自带牌组/难度时锁定对应入口）+ 局内徽章/达成章 + 终局「挑战」行。验收：validate 绿 / rogue 1672（+144）/ scenario 141 / regress 204 零漂移 | 本次会话实测、`docs/ROGUE-PLAN.md` C1 |
| 2026-11-17 | **肉鸽 Stake 赌注难度全框架落地（S1，分支 `rogue-full`，已并入 main）**：Balatro 8 档全表数据驱动（`data/rogue_stakes.json`，数值照 balatrowiki.org 原表）——累积式选第 N 档 = 前面全部档位生效，后续新增/调整难度只改数据文件。引擎挂点：目标分乘比（Green/Purple 曲线加压，乘比分数累积相乘逐位复现原表）、小盲奖励覆盖（Red）、-1 弃牌（Blue）、利息上限/重掷/商店加价/槽位手牌等词表位、小丑贴纸管线（永恒=不能卖不能毁 / 易逝=倒计时归零停摆 / 租借=$1 买入每关 -$3）。开局 `new {stake}` + `stakes` 列表接口 + 前端八宫格与徽章（复用牌组选择那套样式）。验收：validate 绿 / rogue 1383（+130）/ scenario 141 / regress 204 零漂移 | 本次会话实测、`docs/ROGUE-PLAN.md` S1 |
| 2026-11-16 | **扫雷四角永不出雷（I-49，用户提出「有玩家就喜欢点四个角」，已改、未部署）**：`_gen_mines` 的候选池除首击 3×3 外再剔掉四角，三档均适用——纯服务端规则微调，接口/回包/积分/榜单口径零变化，前端零改动（没写进玩法说明是刻意的：这是给爱点角玩家的白给安全格，不主动公开）。**不喂给 `_solvable`**：求解器只认玩家看得见的数字推理，四角安全这层信息不参与免猜判定；代价仅是高级局生成多重掷，实测 15 局平均值 0.33s→0.40s、200 次兜底仍 0 次。验收：`p2_rules_tests` 13/13（新增「扫雷 四角永不出雷」三档多局）+ validate 全绿 | 本次会话实测 |
| 2026-11-16 | **肉鸽「Boss 决策权」批（I-50，用户拍板「决定权还给玩家、不改数值」）**：群友反馈「能玩多久取决于多久碰到失效词条」——查证属实：Boss 进关才可见，且塔罗 22/幻灵 4/小丑 84 里**没有任何一张**能动词条。三件套全不碰计分：① 进 Ante 即预告本 Ante 的 Boss（小盲/大盲关商店就能照着买对策）；② `$15` 起、每次 +$10、每 Ante 2 次的**付费重骰**（盲掷，换完立刻显示）；③ 幻灵「静音键」让本关词条失效（开局前用）。验收 rogue 1106（+20 条）+ scenario 141 + regress 204 零漂移 + 浏览器实测预告行与零 console。**数值软化（debuff 类改削弱）明确不做**，留作后续观察真实死亡分布再决定 | 本次会话实测（脚本在 `.tmp/boss-decision/`）、ISSUES I-50 |
| 2026-11-16 | **外部会话（hy4 预览版）「全站 UI 扫描批」复核（I-48）**：提交 `0948581` 动 15 个前端文件、未碰后端与权威逻辑，方向合理——`--cyan` 未定义、breakout 借用 stocks2 作用域致按钮裸奔、stocks2 顶栏 7 个 id 缺失让 `sk2RenderTop()` 空转，三处都是真 P0 且实测生效。我独立跑了全部门禁（scenario 141/141、rogue 1086/1086、regress 204 零漂移、validate 绿、14 个 js `node --check`、CSS 括号平衡）并补 18 条浏览器断言（页内导航锚点/高亮/44px、390 无横滚、无重复 id、零 console）。**复核后我修**：抽卡 UP 池「本池」口径（后端 `showcase` 补 `locks`，前端按 Σ(锁定‖全图鉴) 现算，消除与「SSR 必出本弹 N 张」的同屏矛盾）、池规格那句话重复显示、量产确认说明缺失、6 个死 `@keyframes`、view-label 中文化收尾。**保留未改**：房号 22px 与骗子酒馆巨字 52–72px 属审美；无限动画清除方向同意。教训：外部会话的自报验收数不可信（`rogue_tests` 在 GBK 控制台会崩，需 `PYTHONIOENCODING=utf-8`），截图也得自己拍 | 本次会话实测（脚本与截图在 `.tmp/review-0948581/`）、ISSUES I-48 |
| 2026-11-16 | **改动复审四项补修完成（I-47，本地验证通过、未部署）**：肉鸽旧局按实际存续牌迁移独立身份，改牌后销毁再复制不再耗尽身份池阻断其他玩家；第二炒股直接撤旧委托保存迁移退款/解冻，重复撤单不多退；ddz/mj/liar 终局离场后重进优先补本人空位并保留账号绑定；满员门禁覆盖共享离场及七类单人会话 token，仍校验游戏与注册归属，单人开局仍须签名。复验：storage 10 / multiplayer 10 / stocks2 14 / access 34 / rogue 1086 / scenario 141；regress 204 零漂移、validate/编译通过、Chrome 32/32；预览对拍 194/194、商店状态机 5/5，194 条算分期望未改。旧引擎实际存档及 HTTP 请求验证通过，未修改真实账本 | [补修证据 §2.4](docs/严格审查与优化建议-2026-11-16.md#24-改动复审的四项补修2026-11-16)、ISSUES I-47 |
| 2026-11-16 | **严格审查首批修复完成（本地验证通过、未部署）**：原 R01–R21 全修，验收另修 R22（第二炒股漏闭合标签隐藏打砖块）和 R23（肉鸽减弱动效未清动画状态，出牌后锁死），共 23 项。账本读失败不再当空站、写失败保原文件；运维写前取得服务同一 OS 锁，统一停服修改，`honor --live` 已停用；回归显式隔离账本/流水；boot 500 保凭证、退出清本机凭证；满员 token、同账号续座、画猜收轮、麻将振听/抢杠、肉鸽稳定牌身份/三章奖励/关底补牌、弹球整局计时、第二炒股初始化/计佣/自选/日榜均补回归。验收：新增 storage 10 / multiplayer 9 / stocks2 12；scenario 141 / rogue 1071 / gomokuai 62 / regress 204 零漂移 / validate 通过；Chrome 32/32，含 1280/390 减弱动效连续出牌、失败终局、通关进店再下一关。旧麻将吃牌及肉鸽改牌未记录的来源历史无法精确恢复，旧委托流水不全则撤余量并退冻结，详见报告 §2.3 | [逐项修复与验收](docs/严格审查与优化建议-2026-11-16.md)、ISSUES I-46 |
| 2026-11-16 | **当前代码严格审查（修复前快照）**：确认 21 项问题（P1 7 / P2 12 / P3 2），重点为账本失败路径、在线运维并发覆盖、回归继承外部数据路径、boot 500 覆盖身份、退出保留凭证、第二炒股初始化不落盘；另有多人牌桌/麻将/肉鸽/打砖块边界问题。隔离验证：scenario 141 / rogue 1042 / gomokuai 62 / regress 204 全通过；现有浏览器回归在入口数量先 21 后 20 的矛盾断言失败，另用 Chrome 复现身份与自选按钮问题。完整范围、证据与修复顺序见本轮报告 | [严格审查与优化建议-2026-11-16](docs/严格审查与优化建议-2026-11-16.md) |
| 2026-11-15 | **肉鸽消耗品卖出（用户问「塔罗能卖么」）**：按 Balatro 所有消耗品可卖，卖价 = 基础买价 ÷ 2 向下取整、最低 $1——塔罗/星球 $1、幻灵 $2；盲注/商店随时可卖，只腾槽换钱，不触发效果、不记使用计数、不覆盖 lastConsumable。`POST /api/rogue/use {token,uid,sell:true}` → `{state,shop?,sold,detail}`；state.consumables 每张补 `sellV`；详情弹层「卖 $N / 使用」双按钮。验收：rogue 976 / scenario 140 / regress 201 / validate 全绿；浏览器水星 $1、隐生 $2、390 无横滚 | 本次会话实测 |
| 2026-11-15 | **肉鸽旧会话秘密牌型 KeyError 修复（线上 500）**：`f690ddb` 加五条/同花葫芦/同花五条后，重启前旧会话的 `handLevels` 只有 9 键，星球升级到秘密牌型或打出五条会 `KeyError: five_of_a_kind` → 500。修法：`ensure_hand_levels(sess)` 缺型补基础值、等级号补 1；`_sessions()` 每次载入统一补齐，`_gain_hand_level`/`score_play` 核心入口再兜底；旧会话无需迁移 state。验收：rogue 982 / scenario 140 / G7 194 / regress 201 / validate 全绿；单测覆盖载入补齐、直接打五条、直接升级三条路径 | 本次会话实测 |
| 2026-11-15 | **肉鸽开局牌组六套（用户拍板）**：开局页可选普通/红/黄/蓝/黑/彩绘，数值照抄 Balatro——红每关 +1 弃牌、黄开局 +$10、蓝每关 +1 出牌、黑 +1 小丑槽/每关 -1 出牌、彩绘手牌 +2/小丑槽 -1；普通无修正。数据 `data/rogue_decks.json`，`POST /api/rogue/new {deck}` 定格进会话、`POST /api/rogue/decks` 下发列表、state 补 `deck`；旧会话/缺省=普通。v1 不做解锁，也不做依赖 voucher/特殊牌堆/等离子算分的九套。验收：rogue 1020 / scenario 140 / G7 194 / regress 203 / validate 全绿；浏览器黑牌组 3 手/6 槽、彩绘 10 手牌/4 槽，390 无页面横滚 | 本次会话实测 |
| 2026-11-15 | **肉鸽献祭死局 + 玻璃副本连碎修复（用户实报）**：① 连续两张献祭烧空手牌后无牌可出，按 Balatro 规则「销毁到最后一张时自动补手牌」——`use_consumable` 在盲注阶段手牌为空时 `_deal`；空手牌 `no_legal_play=true` 并提示认输。② 5 张同点同花玻璃用了 3 张却 5 张全碎：原 `_remove_card_forever` 按 `r:s` 标 `removed=true` 连带所有隐生副本；改 `removed_n` 按副本计数，逐张扣、烧完才整组消失，`deck_total`/`cards_removed`/`_new_deck` 同步按副本数算。验收：rogue 1030 / scenario 140 / G7 194 / regress 203 / validate 全绿；定向单测 8→3→8、空手牌 noPlay、5 张碎 3 留 2 | 本次会话实测 |
| 2026-11-15 | **肉鸽完整版差距盘点（用户要求记录，未立项/未排期）**：当前 84 小丑（58/23/3/0）/150、幻灵 4/18、Boss 13/28（含 5 终局）、标签 8/24、牌组 6/15、Voucher 0/32、Stake 0/8、挑战牌组 0/20；补充包 3 类固定 3 选 1，商店缺 Voucher 位与第二包位，主局为 3 章后无尽而非 8 Ante。建议顺序：Voucher + 商店位 → Standard/Buffoon 包 → 小丑批量（先 20 张闲置贴纸）→ Stake/贴纸 → Boss 终局/Ante8/标签/牌组/挑战。全表见 docs/ROGUE-PLAN.md §8 | 本次会话盘点 |
| 2026-11-15 | **肉鸽重掷不刷新补充包（平衡修复）**：玩家用「幻灵刷钱/隐生复制/重掷找幻灵」在同一家店无限买幻灵包；根因是 reroll 把 shopPack/shopPackKind 一起重生，偏离 Balatro「重掷只换商店卡牌、补充包不刷新」。修法：reroll 只重生成 shopJokers/shopConsumable，pack 保持原样；验收：定向单测通过；全量门禁与并行精彩一手批同工作区，最终计数以合并后为准 | 本次会话实测 |
| 2026-11-15 | **肉鸽精彩一手 · 单次最高伤害榜（用户拍板）**：每人保存一手最佳出牌快照（出牌前小丑/牌型等级/牌组 + 实际手牌 + breakdown，不存 seed，流水最多 40 条）；终局随 `st.rogue_max_hand` 写 `st.rogue_max_hand_hl`。新增 `board=rogue_hand` 前 8 榜，开局页双 tab「最深抵达 / 最高伤害」，最高伤害行点开「精彩一手」弹层可看构筑/等级/流水并复制打法；`dex.me` 补 `bestHand/bestHandHl`，开局页显示个人最佳；旧记录无快照显示「旧记录」。验收：rogue 1039 / scenario 141 / G7 194 / regress 204 / validate 全绿；浏览器 390/1280 双榜、个人最佳、构筑弹层、旧记录行、无横滚 | 本次会话实测 |
| 2026-11-15 | **肉鸽秘密牌型**：五条 120×12 / 同花葫芦 140×14 / 同花五条 160×16（Balatro wiki 原值）；检测优先于四条/葫芦/同花；牌型面板 12 行；随机目标/轨道标签仍只用基础 9 型，避免前期刷出秘密目标。浏览器实测 5 张 Q♠ = 同花五条 3360；验收 rogue 968 / G7 194 | 用户拍板 + 本次实测 |
| 2026-11-15 | **肉鸽愚者按 Balatro 原版修正（平衡审查）**：我们原先让愚者「重放上一张消耗品效果」且允许复制幻灵，形成「愚者 + 隐生」无限复制（Baron/Mime/钢 K 指数叠）。原版愚者只复制上一张**塔罗/星球卡**进消耗品槽，不执行效果、不能复制幻灵；已按原版改，`lastConsumable` 只记塔罗/星球。配合手牌上限 20 兜底。验收：rogue 964 + 浏览器复制水星（槽内出现水星、对子不立即升级） | 本次会话实测 |
| 2026-11-15 | **肉鸽无限叠修复（用户实报，最终口径）**：Baron+Mime+钢 K+隐生可指数叠；根因是愚者 `copy_last` 重放上一张任意消耗品效果且可复制幻灵。按 Balatro 原版改为「只复制上一张塔罗/星球卡到消耗品槽、不执行效果、不能复制幻灵」；复核原版无手牌硬上限，撤掉 20 张隐藏 cap。验收：rogue 968 / scenario 140 / G7 194 / regress 201 | 本次会话实测 |
| 2026-11-15 | **荣誉标识底座（全站「后台专属皮肤」，用户拍板「直接把底座都搭好」）**：给积极测试的群友发**名字颜色 + 前缀符号 + 后缀符号 + 称号**，四项独立可缺。数据 `passes[pid].honor = {c,pre,post,t}`；颜色白名单 5（amber/violet/mint/sky/rose）、符号白名单 10 个单字符 glyph（`✦✧♛⚡⚗♥❀♪⚙⚑`，库里存令牌、下发才是字符）、称号 ≤8 字（去 `<>` 与控制字符）。**用户侧没有任何入口**（`/api/pass/appearance` 不认这个字段），唯一写入口是 `ops.py honor <key> --color/--pre/--post/--title/--clear`（`--list` 列出），非法令牌**直接拒绝不静默降级**。下发：座位/大厅（`hons`）、留言与公告（`h`）、各类榜（`h`）、个人与群友档案、通行证弹窗（`honor`）、各游戏玩家 dict（`h`；五子棋 `blackH`/`whiteH`）。前端统一走 `js/room.js:nameHtml(name,h)`——**荣誉颜色优先于铭牌金色，只染名字本身不整行染色，且颜色总与符号/称号同时出现**（不单靠颜色表达身份，DESIGN §2.2）。**战报名字也装饰**（后端只多回 `nm` 当前名，前端在文本里换第一处出现的名字；改名后的旧战报对不上就保持纯文本，`内测老兵2` 这类子串不误伤）。v1 不做：抽卡/图鉴等装饰位后续再补。门禁：`tests/honor_tests.py` 16/16 + `scenario_tests` 140/140 + `regress.py --save --force` 201/201（形状因新增 `h/hons/honor` 字段整体重存后零漂移）+ `validate.py` 全绿 + 浏览器 11/11（`nmc-violet` + 2 个 `nm-sym` + 称号 tooltip、无荣誉只输出纯名字、390×844 无横滚零 console）。本人**首次见到或荣誉变更时主页弹一张揭幕卡**（复用成就揭幕壳、按 honor 签名去重，只本人弹；reduced-motion 退化静态卡，浏览器 18/18）。当时加入的 `ops.py honor ... --live` 热改已于 **2026-11-16 停用**：读回与重试不能防止覆盖其它业务字段；当前写操作统一停服后取得 OS 独占锁执行，见最新修复结论与 `docs/OPS.md`。**已入 main，未推送未部署** | 用户拍板 + 本次会话实测（脚本与截图在 `.tmp/honor-check/`） |
| 2026-11-15 | **两处显示 bug 修（用户报障）**：① 积分显示统一收两位小数——`fmt(n,dec)` 改为按绝对值半上取整后补符号（`-1.005 → -1.01`，正负对称、不出 `-0`）；② 200% 缩放下红包横幅挡住棋盘——`body.hb-quiet` 让横幅在玩法视图隐藏、`#hbAlert` 收窄并 `pointer-events:none`、`#hbFloat` 窄屏降到 56px。验收：`scenario_tests` 140/140 + 浏览器（顶栏两位小数、390×844 无横滚、零 console）。**已入 main（`e37c737`），未推送未部署** | 本次会话实测 |
| 2026-11-15 | **肉鸽增强/蜡封塔罗无法使用（用户报障）**：前端 `RG_TARGET_FX` 漏 `apply_enh`/`apply_seal`，点「使用」被当成立即结算，服务端 400「选 1~1 张手牌」，玩家再选牌就变成普通出牌。补目标词表；愚者 `copy_last` 改按新增的 `public_state.lastConsumable` 有效效果进选牌模式。实测灵媒上紫封、魔术师上幸运、愚者复制灵媒均成功。验收：rogue 955 / scenario 140 / G7 191 / regress 201 + 浏览器 | 本次会话实测 |
| 2026-11-15 | **肉鸽成就落地（更皮版命名）**：普通三枚——第一次掀桌（打穿三章）/ 不下班的人（总第 14 层）/ 爆分选手（单手 ≥5000）；金铭牌 **「百万亿俱乐部」**（单手 ≥100 万亿）。统计 `rogue_clear3` / `rogue_best_depth` / `rogue_max_hand`，终局 `check_ach` 评估。理论无上限（隐生复制），无复制完美 5 张强化约 4,121 万亿；100 万亿线需 4 张玻璃+多彩+红封。验收 rogue 953 / scenario 140 / regress 201 + 档案页四枚点亮 | 用户拍板 + 本次实测 |
| 2026-11-15 | **肉鸽牌局 P7–P11 并入 main**：84 小丑 / 13 Boss / 8 标签 / 星球 9 / 塔罗 22 / 幻灵 4 / 增强 8 + 版本 4 + 蜡封 4；补齐等级可见性（牌型一览高亮、星球卡当前→下一级、升级 toast）、target 类小丑当前目标、最后一手失败过渡、局外最深抵达榜 + 终局「看排行榜」入口。验收：rogue 937 / scenario 140 / G7 191 / regress 199 / validate 全绿；桌面 1280 + 竖屏 390 实测。**已入 main（merge `e2813ff`），未部署** | 本次会话实测 + 用户合并 main |
| 2026-11-15 | **麻将结算/按钮四修（用户报障）**：① 结算页有副露时只画手牌、副露整块消失 → `_result` 加 `melds`，前端按「副露组 + 手牌 + 胡牌张」排；② 亮出根本不成立的「加杠 2万」→ 候选逻辑拿 34 型比 136 牌号（碰六萬 34型=5 撞二萬 id=5），改按 34 型比副露、立直后不给按钮；③ 荣和时同屏还亮碰 → 有荣和只留荣和；④ 最后一手直接跳终局分数页 → 末局也先停结算页（`_finalHand`），继续/超时才终局，按钮改「看最终排名 →」。验收：scenario 139/139（新增 8 条）+ 浏览器截图（副露组、终局榜） | 本次会话实测 |
| 2026-11-15（二轮） | **UI 框架批二轮修正（未提交、未部署）**：① **P0 修回桌断链**——首页「正在玩」与大厅行合并为唯一 `openRoom(game,code)`，gomoku 走 `gAutoJoin`（`gLoadSession()` 复用 `gq-gomoku` token 才能 force-resume 续坐），其余走 `roomAutoJoin`；`roomAutoJoin` 补白名单守卫（未知玩法不再 `map[game].ok` 抛 ReferenceError 被误报成网络故障）；`RESUME_ROOM_GAMES` 移除 `lianli`（`/api/rooms` 只枚举 gomoku/spy/draw/duel/ddz/mj/liar，它永远过不了 `roomAlive`，是死分支；不为它改后端）。实测：建房→首页恢复卡→点击后房号正确、`gq-gomoku` 的 room/token 与点击前一致、零异常。② **封面主 CTA 改判恢复**：只在「首次完整封面」（桌面、非紧凑条）出现一条导航式 CTA（「去开房区 ↓ / 去抽卡区 ↓ / 往下玩 ↓」），沿用 `jumpTo(...,mark=true)`：滚动+聚焦+短暂高亮，**绝不代点**；回访紧凑条与展开态都不出现；DESIGN §5.2 已重写消掉与 2026-11-06 v3.1 的伪冲突（禁止的是假开始按钮与代点，允许明确标注为导航的 CTA）。③ **事实数字与编号全部改**：首页 hero 题数/贴纸数运行时由 `S.QS.length`/`S.STICKERS.length` 生成（现 18 / 104），封面 quiz lede/标签同源；全站删除功能编号（首页 19 卡、19 处 view-label、封面 kicker 只留英文标签，`cover.js` C 表 `no` 字段删除）。④ **Toast 让位红包浮标**：`body:has(#hbFloat:not([hidden]))` 条件上移（不写死永久偏移，保留 safe-area），390×844 实测两者矩形不相交、浮标收起即回落。⑤ **旧 toast API 收口**：`toast(err)` 等调用点全部迁到 `toastMsg/toastErr/toastOk/toastInfo`，富文本片段走 `toastHtml`，`core.js:toast()` 标 `@deprecated` 且全站零调用。⑥ 健壮性：`showView` 视图白名单守卫（非法值回 home）、`recentLoad` 用 `S.VIEWS` 二次过滤（脏 `gq-recent` 里的 `gomokuai` 不再造空白页）、Dialog `danger+showCancel:false` 焦点回退确认键 + 补 `aria-describedby`。**门禁**：`validate.py` 全绿 / `py_compile` OK / `regress.py --check` 176 零漂移 / `tests/scenario_tests.py` 117/117；浏览器 **108 条断言 0 失败**（verify 69 + verify2 18 + verify3 21，含每个场景的零控制台公共断言） | 本次会话实测（截图与脚本在 `.tmp/ui-batch/`） |
| 2026-11-15 | **全站 UI / 交互框架批落地（未提交、未部署）**：① 共享反馈层 `js/ui.js`——Toast 四类语义（info/success/error/points）、同类合并计数、同时最多 3 条、`role=status`/`aria-live=polite`、文本转义；站内 Dialog（`role=dialog`/`aria-modal`、焦点约束与关闭后归还、Escape=取消、背景锁滚、提交中 busy 防重复、失败留在弹窗走行内错误）；行内错误与按钮 loading。`core.js` 的 `toast/toastPts/toastGrant` 反向委托本文件，30+ 旧调用点零改动（旧 `toast(带 .err)` 自动归错误语义）。② 原生 `confirm()` 6 处全部换站内弹窗（留言/回复/公告bug 删除、速写收起、五子棋与人机投降），文案写清对象+后果、危险键红、默认焦点在取消。③ 按钮补 danger/loading 层级（hover 不变琥珀）、字号收敛 14/12/16、手机输入框 16px、主按钮 44px。④ 首页「正在玩 / 最近玩过」只认本机真实痕迹（`gq-<game>-away` / `gq-<game>` 会话 / `gq-rogue-live` / `gq-mines-live` / `gq-quiz-progress`），且房间必须在 `/api/rooms` 里仍 alive 才列，无内容整块不占位；分区条手机 sticky + 当前分区 `aria-current`；手机 DOM 顺序把身份/进行中/活跃房间提到游戏库之前（display:contents + order，桌面布局零变化）。⑤ 封面减负：`gq-cv-seen` + `gq-view` 事件分「首次完整 / 回访·手机紧凑条 `.cv-mini` 可展开」，删掉主 CTA「去开房 ↓」重复引导（DESIGN §5.2），麻将横屏隐藏与肉鸽不受影响。**门禁**：`validate.py` 全绿、`regress.py --check` 176 条零漂移、`tests/scenario_tests.py` 117/117、浏览器 73 条断言全 PASS（360×800 / 390×844 / 768×1024 / 1280×800 + 844×390 横屏）。**遗留**：封面/首页 4 处事实数字漂移未改，等拍板（ISSUES §一 第 10 条）；抽卡/反应测试页内导航（DESIGN §14 第 4 步）不在本批 | 本次会话实测（截图与验收脚本在 `.tmp/ui-batch/`） |
| 2026-11-14 | **账号自助改资料（密码 + 用户名）**：用户拍板「想改密码和名字」。通行证弹窗（点右上角名字）→「改名字 / 密码」，同一层弹窗换内容。`/api/auth/profile` 改名同时写 `users[].name` 与 `passes[pass].name`（`pass_display` 先读档案名，只改一处会出现「改完名字没变」），历史留言/战报署名读时渲染所以立刻跟着变；`/api/auth/password` 验旧密码、复用 `AUTH_FAILS` 限流（错 8 次锁 5 分钟），只换 salt+hash、`pass` 不变（别处登录不掉）；ID 是登录键不改，空名/超 16 字/换行一律 400 不静默截断。验收：scenario 131/131（新增 14 条 HTTP）+ regress 178 条 + 浏览器真路径（UI 注册→改名→改密码→旧密码登录失败/新密码成功）+ 360/390/1280 视口无横滚。施工在 `user-profile` 分支 | 本次会话实测 |
| 2026-11-14 | **全站 UI / 交互设计指南定稿**：`docs/DESIGN.md` 统一弹窗、Toast、字体、颜色职责、导航、组件状态、响应式、无障碍与新功能验收；`AGENTS.md` 已设为所有设计和新增功能的开工前必读。新增必须遵守，旧页面随触及组件渐进迁移，不要求一次性重构 | 用户拍板 + 本次 WorkBuddy 文档整理 |
| 2026-11-14 | **游戏股完工**：`gq/games/stocks.py` 整体重写——股价改游玩热度驱动（三通道公式+去重信号+锚回归），积分直连（盈利过 curve_award、做空全额保证金 2×p0 爆仓），旧模拟盘清零留档 `_backup/`；池子白名单 `data/stocks.json`（rogue 条目待其合 main 自动开盘）。验证：`tools/stock_sim.py` 48 配置全 PASS（刷手 +0.43%/天、组织者溢价 +2.83%/天为设计内最大合法 edge）+ stocks_tests 22 条 + regress 176 全对 + 浏览器验收零控制台错误。**施工在 `stock-dev` 分支，未合 main 未部署**；设计/否决原因/红队修法记 ISSUES §五 | 本次会话实测（红队子 agent 评审 + 用户逐条拍板） |
| 2026-11-05 | 功能已冻结，本地验收通过（52/52 接口回归 + 浏览器全链路）；已入库 main，线上部署状态以服务器为准 | 修复批次的回归实测 |
| 2026-11-05 | P0 已修：静态服务改白名单，`state.json` / `app.py` / 词库不再可直读 | 隔离实例实测 404 |
| 2026-11-05 | 通行证 = uuid + `HMAC(SECRET, uuid)[:32]`，服务端只信这一对；改 `SECRET` = 全群积分图鉴作废 | `sign`/`pass_id` |
| 2026-11-05 | 题库结构被 `validate.py` 锁死：14 题 / 8 卡 / 单轴 main / 每卡 ≥3 题 / 28 对区分度 ≥2 / 可达性全绿 | 脚本实跑 |
| 2026-11-05 | 群身份：**用户本人 = 群里的「琉璃喵」（QQ 1530483582，画师）** | 用户确认 |
| 2026-11-05 | 题库文案全部来自 `资料/聊天记录导出-2026-11-05/` 的实录原文；搜不到原文的梗不入题（元宝总结有过转述失真） | 逐题核对 |
| 2026-11-05 | 本群是"上班摸鱼群"，有数据支撑：9–17 时条条破万（11 时 16129 条最高），凌晨只有几百条 | `fts_group.jsonl` 时段统计 |
| 2026-11-05 | **迁移后核验通过**（ZCode 会话）：代码=文档（47 接口 / app.py 2229 行 / index.html 2192 行）；`validate.py` 全绿；隔离实例冒烟全过（拦截页 / `?k=` 换 cookie / 白名单 404 / pass boot）。**同日补齐**：`资料/README.md`（资料脱离 git 也能看懂）、README PowerShell 启动注、DEPLOY 冒烟 curl 需先换 cookie（原清单直接 curl `/api/*` 会 403） | 本次实测 |
| 2026-11-05 | **gate 防枚举上线**：同 IP 10 分钟内错 30 次 `?k=` 后参数被整体无视；错误响应与"没带口令"逐字节一致（枚举者看不出这是个口），限流期间正确口令也被吞、窗口过后自动恢复。隔离实例实测：body 一致 / 无 cookie / 正确 k 303 / 30 次后正确 k 变 200 | 本次实测 |
| 2026-11-05 | **gate 伪装改版（用户提出）**：砍掉"口令进站"拦截页（`GATE_HTML` 已删），无 cookie 时全站任何路径（GET/POST、页面/接口）统一回 nginx 风格 401、逐字节一致——扫描器看不出"有口令"存在；进站只能靠带 `?k=` 的链接（前端 KINV 自动拼分享链接）。与同日加的爆破限流（30 错/10 分钟/IP）叠加。隔离实例实测：6 条路径全 401 同 body、正确 k→303+cookie、限流期仍 401 同 body、POST 同 401 | 本次实测 |
| 2026-11-05 | **扫描者日志上线（用户提出）**：无 cookie 的请求（401/303/限流）逐条写 `access.log`（JSONL：时间/IP/方法/路径含试的 k/状态/UA，超 5MB 轮转 `.1`），正常进门流量只在内存计数不逐条记；`ops.py scan` 出 Top IP/UA/路径汇总，试对过口令的 IP 打 `*`。日志含口令明文，待遇同 state.json 不外传不进 git。隔离实例实测：轮转触发、6 种扫描行为全部记录、401 响应不受影响 | 本次实测 |
| 2026-11-05 | **伪装补漏 + 自愈（本会话复盘）**：① HEAD/OPTIONS 不再走 501 默认页（那是 http.server 指纹），改回与 GET 一致的 401 无 body；② `Server` 头重写为 `nginx`（原来直接暴露 `BaseHTTP/0.6 Python/x`）；③ 前端 boot 五个 fetch 加 `gjson` 守卫：API 返 401 且本地存有口令（`localStorage.gq-k`）时自动带 `?k=` 重新进站，修掉 cookie 丢失后白屏；④ app.py 行尾统一回 CRLF（此前误转 LF 造成 4801 行假 diff，真实 diff 598 行）；⑤ `.gitignore` 补 `.workbuddy/`。全部隔离实例实测通过 | 本次实测 |
| 2026-11-05 | **署名与战报改名修复（用户报障）**：① 战报存的是事件时名字快照，匿名玩→注册后战报仍显示无名氏 → 修复：`/api/reports` 读取时把 `无名氏·pid尾4` 用当前名字重渲染（尾 4 冲突则不动）；② 留言/评论原先完全不记作者 → 现在写入时存 `pid`（`/api/message`/`/api/comment` 接受 `pass`+`sig`，不带=匿名），读取时（board/state feed）渲染当前名字，注册改名后历史留言自动更新；前端留言卡/评论/首页 feed 显示署名。端到端实测：匿名留言→注册→历史留言/评论/战报/首页 feed 全部显示新名字，无证留言仍是无名氏 | 本次实测 |
| 2026-11-05 | **认领墙崩溃+回复变新留言修复（用户报障，一个根因）**：state.json 残留早期脏数据 `card:"opener"`（非合法卡 id），前端 renderBoard 认领墙分组后 `byId()` 拿到 undefined，`t.color` 抛 TypeError 落进 loadBoard catch 显示"留言加载失败"；回复框因此渲染不出来，用户把回复打进主输入框 → 变成新留言。修复：① `normalize` 加载时把非法 card 洗成 None（脏数据自愈）；② renderBoard 护栏，未知卡的留言降级进闲聊区。带毒数据端到端实测：board 200、毒卡洗净、回复正常挂进原留言；8787 实测她带 pid 的留言正确显示"琉小凜" | 本次实测 |
| 2026-11-05 | **新坑：孤儿进程抢端口**。Git Bash 后台起的测试实例用 `ps|grep|kill` 杀不干净，孤儿进程占着端口且内存是旧代码，后续"测试通过"可能测的是老进程的应答（本次实际抓到 9:46 的孤儿在 8791 回旧拦截页）。正确姿势：`netstat -ano` 按**端口**查 PID 再 `taskkill //F //PID`，测完必须核实端口已清空 | 本次实测 |
| 2026-11-05 | **管理方案定稿**：不建 web 管理后台（冻结规矩+少攻击面）。新增 `ops.py`（show/grant/resetpw/top/scan，import app 复用 load_state/save_state/hash_pw）+ `docs/OPS.md`。写操作标准流程 = 停服 → ops.py → 起服；scan 只读日志可随时看。管理员日常由 AI 走腾讯云 TAT 远程命令执行或自己 SSH | 用户拍板 + 实测 |

- **2026-11-05：首页 UI 改造批（手机+PC，用户拍板「都改」，已入库 main）**：只改 `index.html` 的一串前端批——13 卡重排「日常 / 单人刷榜 / 联机房间」三组 + PC 1024/1200/1600 三档断点 + 主区/侧栏双栏、侧栏取消内部滚动改自然高度、活跃房间行整行可点（over/results 也给按钮）、红包播报条（浮标补点击/角标）与大厅 `0/2 对局中` 修正（`/api/rooms` 按 `PRESENCE` 心跳判活、无人房剔除）、翻牌记忆与扫雷棋盘按可用宽度自适应（`chimpFit()` / `mnCellPx()`；1366 保留轻滚的取舍在 git log）、首页积分榜条形图 + 我的小档案（贴纸头像/图鉴环/段位）+ 30 天进度条。选型判断（防翻案）：`/api/leaderboard` 无时间序列、零外部请求红线不引 Chart.js → 只做诚实的条形图；`view-profile` 是孤儿视图，补直达入口而非新做站况 KPI。可及性（对比度/触控热区/键盘等价/焦点）同批补齐。逐条实测数字与改前备份路径在 git log。（来源：本次 WorkBuddy 会话实测）


## 当前状态

- **2026-11-17：成就铭牌四档化（铜 / 银 / 金 / 彩虹）**：揭幕大卡与档案格按档位上色。麻将 12 枚稀有役保持**金**；五子棋「执白传说」降**铜**；肉鸽单手 100 万亿→**银**、1 垓（10^20）→**金**、1 秭（10^24）→**彩虹**。10^32 不设档：实测 8+ 负片构筑可到 10^32，属理论极限，避免出无人可达的第五档。档位表在 `gq/points.py::ACH_TIERS`，`/api/pass/profile` 的 `ach[]` 增 `tier` 字段；前端揭幕/档案/首页铭牌 chip 同步上色。门禁：validate / rogue 2529 / scenario 141 / regress 204 / G7 194；浏览器预览银/铜/彩虹揭幕样式通过。

- **2026-11-17：肉鸽牌局完全体收官（分支 `rogue-full`，已推 origin）**：卡池4 47 张素材入库（贴纸 104→**151**，gacha 新增 `up4`），剩余 66 张小丑全部落库（**150 张 = Common 61 / Uncommon 64 / Rare 20 / Legendary 5**，数值逐字照 balatrowiki）。至此非小丑系统（Voucher 32 / Stake 8 / 包 15 / 挑战 21 / Boss 28 + Ante 8 / 牌组 16 / 标签 24 / 幻灵 19 / 稀有权重）+ 小丑 150 全部齐平 Balatro；The Soul 传奇池自动点亮（全局权重仍 0）。门禁：validate / rogue **2518** / scenario 141 / regress 204 / G7 194 全绿；浏览器终验过抽卡 151 张 + 五池 + `up4`、图鉴 0/150 四档筛选。**已合 main 并推送（merge cd6da99 / 基线 7dee1ba）、未部署**；下一步部署按用户安排。

- **2026-11-17：肉鸽牌局补齐到「只差贴纸」（worktree `group_quiz-rogue-full` 分支 `rogue-full`，未合 main 未部署）**：Voucher 32 / Stake 8 / 补充包 15 / 挑战 20 / Boss 28 + Ante 8 终局 / 牌组 15 / 标签 24 / 幻灵 18 / 稀有度权重 + 66 张缺卡机制预埋。**剩余工作 = 66 张小丑数据行 + 对应表情包贴图**（5 张传奇只从 The Soul 出）；机制已全部预埋，补卡只加 JSON + 贴图。本地门禁全绿：validate / rogue 2480 / scenario 141 / regress 204 / G7 194；浏览器冒烟通过（16 牌组/21 挑战/开局/手牌/等离子目标 ×2）。细节见 `docs/ROGUE-PLAN.md`（V1/S1/PC/C1/B8/D2b/T2/S2/C2/J1/J2）与 `docs/ISSUES.md` 归档索引。

- **2026-11-17：肉鸽 B8 Boss / Ante 终局结构（worktree `group_quiz-rogue-full` 分支 `rogue-full`，未合 main 未 commit）**：`data/rogue_bosses.json` 13→**28**（Balatro 全量：23 普通 + 5 终局 showdown，min_ante/reward 照 wiki 原表）；主局改 Balatro 口径——**Ante 1~8（24 关，曲线换真实 8 章表 ×0.8），Ante 8 打终局 Boss，无尽层 Ante 9 起、每 8 章一个终局 Boss**；普通 Boss 缺的机制全部补进引擎词表（Hook 每手弃 2 / Ox 清钱包 / House·Wheel·Fish·Mark 面朝下 / Club·Window 削花色 / Pillar 削本 Ante 已打牌 / Serpent 恒抽 3），5 个终局 Boss 专属机制（Amber Acorn 翻洗小丑 / Verdant Leaf 全削直到卖 1 张小丑·盲注可卖 / Violet Vessel 6× 血 / Crimson Heart 每手禁用 1 随机小丑 / Cerulean Bell 强制选中 1 张手牌）；终局奖励 $8（数据 param.reward）。旧会话 `migrate_boss_ante` 兜底（bossDefs 重定格 + bossNext 撞终局位清空），ante 公式自洽无字段迁移，挑战 force_boss / no_skip / ban_* 与 Stake / Voucher / 补充包全部不受破坏（force_boss 不分池，Ante 8 也让 The Wall 生效）。规范/挂点全文见 `docs/ROGUE-PLAN.md` B8 段。四门禁全绿：validate / rogue 1833 / scenario 141 / regress 204 零漂移 + G7 194/194。

- **2026-11-17：肉鸽四连批（worktree `group_quiz-rogue-full` 分支 `rogue-full`，V1→S1→PC→C1 未合 main）**：Voucher 信物全框架（32 张数据驱动，commit 8513550）→ Stake 赌注难度八档（累积式 + 永恒/易逝/租借贴纸，commit b2659a8）→ PC 补充包完整化（`data/rogue_packs.json` 15 包 = 5 类 × 3 尺寸，wiki 原表，commit 6307bf9）→ **C1 挑战牌组框架**（`data/rogue_challenges.json`：deck/stake/起始构筑/rules 修饰/goal 目标全词表；4 个样例照 wiki + 本站样例；后续加挑战只改数据文件）。规范/挂点全文见 `docs/ROGUE-PLAN.md` C1 段。四门禁全绿：validate / rogue 1672 / scenario 141 / regress 204 零漂移。C1 未 commit（等用户验收）、未部署。

- **2026-11-13：rapfi 兼容运行时脚本化重建（tools/build_rapfi_compat.sh，已入库 main）**：判据——仓库自带 linux 引擎要 glibc 2.34，部署机 Ubuntu 20.04 是 2.31，直跑报 `GLIBC_2.34 not found`；而引擎起不来时 `gq/games/gomoku_ai.py` 会**静默退回随机落子**（D3-5「高手/必胜级」实际乱下，押注 ×5/×25 可被稳赚），属经济安全问题。脚本固化镜像 URL 与 jammy 包版本（libc6 2.35 / libstdc++ 12）、内置 START 15 自检与 sha256 输出，在目标服务器跑一次即重建 compat 运行时。**compat 产物与 run-rapfi.sh 不入 git**（.gitignore 已挡）；systemd 单元必须加 `Environment=GQ_RAPFI_BIN=<仓库>/vendor/rapfi/run-rapfi.sh` 指路，否则代码仍走默认路径。服务器 glibc ≥ 2.34（如升 22.04+）后整层可删。（来源：tools/build_rapfi_compat.sh 头注 + docs/README 部署记录）

- **2026-11-12：五子棋人机批（用户拍板，已入库 main）**：五档 AI——D1/D2 内置 Python 启发式（实测结论：rapfi 压到 100ms 一手对休闲玩家仍碾压，低档不用引擎）、D3-5 rapfi 引擎按每手 300ms/3s/12s 切档。押注仅 D3-5：10~100 分、5 的倍数、3 局/天，创建时**先扣押金托管**（弃局/过期=认输、押金沉没，防「快输就关页」白嫖），赢=退押金+押金×**2/5/25**、**赢利直接进 pts 不走曲线**（「翻倍」是明确承诺，被降速偷偷打折=诈骗），平退押金。**执白加成 `WHITE_BOOST=2` 仅 D3-5**：赢局奖励与押注倍数 ×2；D1/D2 执白不翻（否则「执白打 D1」成最优刷分路线）。D1~D5 胜率 90/75/50/20/3~5% 全是拍板时的推测，**上线后按 plays.db 分难度×分颜色胜率回校**（log extra 记了 color）。（来源：gq/games/gomokuai.py + tests/gomokuai_tests.py 29 条）

- **2026-11-12：麻将 AI 补位批（用户拍板，已入库 main）**：`gq/games/mj_ai.py` 启发式 v1（打牌向听贪心 + 安全度/孤张/避宝牌，鸣牌荣和必和，不 import mj.py 防环）；1 人 + 3 AI 补位开局（`startOpts.ai`），AI 走 `bot:N` 虚拟座位不吃积分；**AI 局拒底注**（AI 不参与积分，进注结算会账目不平）；人类全部离场只剩 AI 即回收房间。顺带修出存量 P0 **R-10**：鸣牌窗口跨存盘整体失效——`pending["offers"]` 以 int 座位号为键、`json.dump` 落盘必变 str，8 秒鸣牌窗口 vs 700ms 轮询必然跨存盘 → 吃/碰/杠/荣按钮从不出、带荣和候选的窗口到点轮询 500；`mj_norm_offers()` 统一键归一修复，scenario 用「JSON 往返后 view 出按钮」锁死。（来源：gq/games/mj_ai.py + tests/scenario_tests.py）

- **2026-11-12：首页配色 v3.1「全屏单光谱」（用户拍板，已入库 main）**：三个新入口把联机组顶到 9 张，v3 的 `nth-child --i` 梯子只写到 6，新卡跌回 `--i:0` 与五子棋撞色；首案 24° 续环被否（18×24° 超一圈、底部撞日常组），拍板步长 = 360°÷18 = **20°**、三组起点 350/70/170、末张绕回首张闭合。**下次加游戏入口的 4 步规程（免得重推）**：① HTML 加 `.module` 按钮；② 重算 step = 360°÷新总数 N，按「下一组 h0 = 上一组 h0 + 组卡数×step」重推三组 `--h0`；③ **`nth-child(n){--i:n-1}` 梯子必须覆盖到最大组的卡数**（这次漏的就是这步）；④ headless 验证 N 色互异 + 步长恒定 + 末张绕回首张。18 色全清单与旧 15 张的色相迁移记录固化在 `index.html` 光谱 CSS 注释。（来源：index.html 注释 + 本次 WorkBuddy 会话实测）

- **2026-11-12：根目录写入规则落 `AGENTS.md`（用户拍板）**：规则 = 测试进 `tests/`、备份进 `_backup/` 带日期原因、一次性预览页用完即删、根目录入口层封清单、新增「跑 app.py 必需」文件同步 `regress.py` COPY 列表——全文见 `AGENTS.md`，BRIEF 不复述。2026-11-13 凌晨已按方案清理完毕（8 个测试 `git mv` 进 `tests/`、旧备份归档 `_backup/`、删 `mines-fx-preview.html`、清 access.log；scenario/p2/liar/gomokuai 各测试归位后全绿）。（来源：AGENTS.md + 本次清理实测）

- **2026-11-12：骗子酒馆经典扑克牌（用户批准，已入库 main）**：2~4 人扣牌质疑+六膛左轮玩法；规格全表见 `docs/ISSUES.md` 第六节，服务端 `gq/games/liar.py`、前端 `js/liar.js`。验收：liar_tests 25/25（含 2/3/4 人共 60 局模拟）、原接口回归 + 浏览器实流零错误。真机 iOS 未测；新增后端模块需重启服务生效。（来源：本次自动回归与浏览器实流）

- **2026-11-06~10：抽卡 UP 池两弹（用户拍板，已入库 main）**：第一弹 39-49（11 张，2026-11-06，其中 40 与 47 重复已下架）、第二弹 50-76（27 张含 7 动图，2026-11-10），图鉴 38→**75**；`data/gacha.json` 开 up1/up2 池，SSR 槽锁本弹头像组、费率一致（SSR 10%/单抽 20/十连 180），**加弹 = 加卡 + 加池配置，零代码**；文案要改直接编辑 `data/stickers.json` 后重启。坑：`stickers.json` 是 LF、`gacha.json` 是 CRLF，写回按各自行尾否则整文件假 diff。（来源：本次 WorkBuddy 会话实测）

- **2026-11-09：ECharts 解冻（用户批准，AI 必须遵守）**：用户原话「加 echart 吧，这样整个项目的所有图表都不用自己手写了，批准加 echart」。**第三方依赖红线已改为「默认不引 + 破例清单」**，Apache ECharts 5.5.1（Apache-2.0）以 `vendor/echarts.min.js` 落地，**按需加载**（进炒股页才注入 script）、不连 CDN、不引 npm/构建链、加载失败降级静态 SVG。全站目前只有炒股 K 线是带坐标系的数据图表，其余 canvas/SVG 是画布、棋盘、连线与装饰图，不迁。完整规格与踩坑见 `docs/ISSUES.md` 第六节 I-35 表。（来源：本次 WorkBuddy 会话实测，含 8863 隔离实例探针与宽窄屏截图）

- **2026-11-09：服务器双实例格局（用户拍板，AI 必须遵守）**：`106.52.115.47` 上现在跑**两个实例**——**8787 = 正式服**（systemd `group-quiz`，群友在用），**8788 = 测试服**。**用户让加积分/改数据而没说哪台时，必须先问清楚目标服务器再动手**，不许默认 8787。（用户 2026-11-09 原话拍板）

- **2026-11-07：两条延后裁定（用户拍板，别抢在触发条件前做）**：① **I-26 纪念册导出**等关服前 7 天再开工（Lighthouse 12-04 到期 → 触发日 11-27 前后，形态 c 复制文案+分享链接先上）；② **I-02 头像上传自定义图短期不考虑**——没人提过诉求，代价是新增静态目录白名单 + 类型/大小校验 + 存储位置 + 隐私与外链面，开了就得长期背着。（来源：本次 Qoder 会话，登记在 `docs/ISSUES.md` 第一节第 6、7 条）

- **2026-11-13：游戏冻结解除（用户拍板）**：原「功能冻结、**不要再加游戏**」作废，新增游戏/玩法恢复立项。流程不变：开工前仍在 `docs/ISSUES.md` 第六节登记并补规格表（形态 / 防伪等级 / 积分口径 / 次数墙 / 验收），历次解冻记录都在那一节；**非游戏类功能的「范围外默认不做」不受此条影响**。P0–P2 单人刷榜六游戏 / 架构批 / UNO+拼大小+偷菜农场等历史立项已随 ROADMAP 并入 `docs/ISSUES.md`（**旧 `docs/ROADMAP.md` 已删除，一切引用指 ISSUES.md**）；UNO/拼大小/农场仍挂牌「已立项未排期」，⚖ 护栏数值开工前用户拍板。
- **2026-11-06：架构批 A/B/C + 头像下发（用户拍板「进程内模块 API 不拆微服务」，已入库 main）**：`gq/registry.py` 注册表 + `gq/rooms.py` 共享房基建（app.py pkgutil 扫 `gq.games`，**新游戏落一个 py 即接入、app.py 零编辑**，app.py 3017→1242 行）+ `validate.py` 架构卫生白名单（游戏禁 import app.py）+ 老游戏全迁入 + 段位随游戏注册（`tier_fn`）+ 抽卡配置化 + 外观槽位 + `points.transfer`（炸金花前置，护栏 ⚖ 待拍板）+ `avatar_of` 头像服务端下发。契约见 `docs/SYSTEM.md`，归档 ISSUES I-04。**两条经验**：① regress 基线对没覆盖的路径天然失明，迁模块/改行为必须带活房实流补测（spy.py 漏 import、tiers_view 作用域错都是 regress 全绿下实流抓出来的）；② 基线对带凭证才走到的分支（如 profile 200 形状）是盲的，新功能形状变化要 `--save` 重存。（详见 ISSUES §八坑 5；来源：本次 ZCode 会话实测）
- **上线与部署（2026-11-05 14:19）**：广州 Lighthouse `lhins-mhusl409`（公网 `106.52.115.47:8787`），systemd `group-quiz` 守护（开机自启、崩溃自动拉起）+ 每日备份 timer（04:30）。部署坑：TAT 连接器**禁止命令含裸 IP `127.0.0.1` 与写 cron**，用 `localhost` 与 systemd timer 绕开。30 天倒计时至 **2026-12-04** 实例到期，下架前备份清单见 `docs/DEPLOY.md` 第七、九节。

- **仓库上 GitHub（2026-11-05）**：私有仓库 `https://github.com/LiuRin/GroupChat_Game`（用户拍板私有 + 群友做协作者；公开路线被否——SECRET/进站口令/服务器 IP 均已入库，公开前须脱敏且 SECRET 与口令必须换新值）。注意：私有仓库里 `docs/DEPLOY.md`、`docs/OPS.md` 含服务器 IP 与 SSH 命令，**协作者可见**，拉人时知悉。

- **对外定位（2026-11-05）**：从「30 天小测装置」改为「群友小站 · 上班之后记得来聊天」；30 天倒计时保留；文案改「不登录也能玩 / 小测不点真名」，不再宣称「无账号 / 不落盘身份信息」。
- **上线反响（2026-11-06，48h 群消息 2060 条、15 时峰值 293 条/时）**：外号「璃哈游」、特征卡对号入座自发开玩；反馈清单见 `资料/聊天记录导出-2026-11-05/launch_review_2026-11-06.md`——P0 重复注册刷分上线当天已修（I-23 迎新每 IP 每日一次），P3「经济枯燥」呼声由收益曲线与新批承接。（来源：QQ 聊天库 FTS 热拷提取）
- **2026-11-06：牌桌批（已入库 main）**：麻将改名「璃魂麻将」（**游戏 id `mj`、接口、存储键一律未动**；`personalities.json` 的「雀魂」是实录原文不改）；牌桌首帧空白两 bug（渲染前查未插入 DOM 的节点，I-05/I-06 归档）；斗地主 `ddzFit()` 牌宽按屏宽自适应（写死 52×74 → 1366 64×91 / 1920 72×102）；手机横滚最左一张被裁（flex 居中溢出双向溢出，改 `flex-start` + 首尾 auto margin，R-23）。真机 390 / iOS Safari 未实测的部分见 ISSUES 第三节。（来源：本次 WorkBuddy 会话实测）
- **2026-11-06：首页 UI 批（已入库 main）**：留言 140→**1000 字**（`MAX_MESSAGE`；评论/回复仍 140）+ 留言卡手机防挤 + 点赞按钮上首页 feed；字符画铺满 hero 元素（2:1 比例、横向顶满、上下裁掉）+ header 倒计时进度条（侧栏 daysCard 删除）。顺手抓出 I-08（`setPool` 引用不存在的 `#poolHint` → boot 整链静默失效，归档 ISSUES）。（来源：本次 WorkBuddy 会话实测）
- **2026-11-06：牌桌暂离/回桌（I-07，已入库 main）**：局中退出重进丢手牌+丢 token 的双层根因（shell join 对离开座位一律回观战、前端把 undefined 写进 token 存储）→ `resume_player(force)` 凭原 token 续坐清 `left` 位、前端「暂离牌桌」只清 room 不清 token。边界：已丢 token 的历史座位找不回（token 是唯一凭证，不做按名字认领防冒领）。（归档 ISSUES I-07；来源：本次 WorkBuddy 会话实测）

- **2026-11-06：个人资料与成就批（已入库 main）**：个人资料/群友档案补斗地主、璃魂麻将段位 chips 与战绩行 + 成就分组展示（服务端 `tiers_view`/`ACH_DEFS` 早就齐全，纯前端缺显示）；稀有成就 +8（麻将 6 + 斗地主 2，36→44）、铭牌稀有役 +10（清一色/国士无双等，判定改走 yaku_id 精确埋点，44→54）、二倍役满拆独立铭牌（54→**56**、铭牌 10→**12**，归档 I-33）；成就/铭牌佩戴（I-12：`APPEARANCE_SLOTS` = avatar/nameplate/badge，`NAMEPLATE_IDS` 三处一致由单测锁死）+ 扫雷通关光波（I-17）。历史计数无形状信息不回溯。（来源：各批会话实测，归档索引见 ISSUES 第七节）


- **2026-11-06：前端拆分步 0–4（已入库 main）**：index.html 4741→**1234 行**，内联 JS 迁入扁平 ESM（零构建）：boot/core/http/store + 游戏逐文件外拆；showView 留 boot.js（写 view 状态+循环依赖），poll.js 工厂查证后取消（六处轮询本就各自带 view/hidden 双守卫，统一工厂反增冲突面）。施工图与全部坑在 `docs/archive/PLAN-frontend-split.md`（已归档）；拆分验收纪律（终局分支各跑一次 / 属性级探针 / 消费方提供方成对提交）已提炼进 ISSUES §八坑 1/2/3/11。（来源：本次 WorkBuddy 会话实测）

- **2026-11-06：收益递减曲线 + 红包联动（用户拍板数值，已入库 main）**：`gq/points.py::curve_award` 五档（0–150 全额 / –300 八成 / –500 六成 / –750 四折 / 之上每次 +1），`grant_daily`/`grant_solo` 都走它，**单人共享池 `SOLO_DAILY_PTS` 取消**（曲线独管，I-10）；次数墙 gk/rx/du/sp/dw ×3，**ddz(10)/mj(6) 刻意未抬**（兼作下注流量闸）。红包池 240→600、单包按 `online_count()` 联动。**三条要记**：① 经济层并没有真正集中——五子棋（gomoku.py 本地 `grant()`）与反应测试（app.py 内联记账）绕过 points.py，**改经济规则必须先全搜 `["pts"] +=`**；② 曲线按名义累计不按到账累计（顶档时到账 1 分仍推进名义 5 分），按到账算顶档永远到不了；③ 在线人数必须用 `online_count()`（30 秒窗口过滤），`len(ONLINE)` 会把掉线的人算进包额。（来源：本次 Qoder 会话实测）

- **2026-11-06/07：牌桌 v2 + 全站视觉 v3 + 封面 CTA v3.1（已入库 main；v3 视觉在 worktree `ui/beautify-20261107` 开发后 `--no-ff` 合回）**：牌桌 v2 = 斗地主/麻将台面四格仪表、对手牌背卡、行动条主次、台面下战报网格、`mjFit()` 手牌同比缩放（审美取舍：**不做会挤压主区的右侧双栏**）；全站 v3 = 统一封面注入（`js/cover.js`）、type scale（`--fs-*`）、抽卡翻牌动画、全站空态卡、窄屏触控 ≥40px；CTA v3.1 = 封面主按钮降级为导航（滚动+聚焦+1.5s 高亮，**绝不代点**——抽卡扣分/开房有副作用），页面唯一主按钮交还 panel 里那个真实开局控件，selector 映射在 `js/cover.js` 的 `GO` 表。（来源：本次 WorkBuddy 会话实测）

## 踩过的坑（结论级）

1. **改 `data/*.json` 必须重启服务。** `TYPES_DATA` / `QUESTIONS_DATA` / `STICKER_DATA` / `RATES` 都是模块级缓存，只在启动时读一次。例外：`spy_words.json` / `draw_words.json` 每次开局重读，可热替换。
2. **两套 ID 空间别混。** 表情包是 `"01"`–`"38"`，小测卡是 `worker`/`night`… 校验图鉴用 `STICKER_IDS`，不是 `VALID_CARDS`。
3. **任何服务端会改的本地状态，客户端只当缓存。** 五子棋座位颜色以服务端返回的 `you` 为准（历史死锁：换先后一端颜色过期，双方都动不了）。
4. **画猜笔画 `seq` 必须以服务端返回的权威 `len` 为准**，失步就全量重拉；POST 必须串行，并发会乱序丢笔画。
5. **Windows 上并发读 `state.json` 会和 `os.replace` 撞共享冲突**，静默返回空状态 → 全站白屏。已用读取重试 + 线程唯一 tmp 名解决，别改回去。
6. **Git Bash 里 curl 发中文 JSON 会按 GBK 编码**，服务端解析 400。测中文接口用 Python `urllib` 发 UTF-8。
7. **测试别动真 `state.json`。** 复制 `app.py`+`data/`+`index.html`+`stickers/` 到临时目录，起独立 `PORT` 的实例。
8. **新增前端静态资源必须登记白名单**（`STATIC_EXACT`/`STATIC_DIRS`/`STATIC_DATA`），否则 404。也永远不要为方便放开 `data/` 整目录。
9. **`/` 和白名单是两套路径口径。** `_safe_path` 把 `/` 映射成 `index.html`，但 `static_allowed()` 吃的是原始路径（`/` → `""`）→ 会判 404。2026-11-05 实测：输完口令跳回 `/` 直接 404（前门是坏的），已修成 `rel = path.lstrip("/") or "index.html"`。**以后改静态服务，`/` 和 `/index.html` 必须都测。**

## 数据和素材的来源

聊天记录导出的全部细节（解密路线、字段表、已知缺口）在 `资料/聊天记录导出-2026-11-05/README.md`，本文件不复述。
记三条要命的：
- **统计用 `fts_group.jsonl`**（文本最全，2022-12-05 起，21.1 万条）；要表情包元素用 `group_907793802.jsonl`。
- 主库 **2026-01-24 之后整段损坏**，那段只有文本、没有表情包元素——**是已知缺口，不是数据错误**。
- 按 md5 统计表情包**不可靠**（QQ 发送会重编码，桌面手存的图和消息里 md5 大多对不上）。

## 相关记忆

- **模拟炒股2 拆出 main（2026-11-12，用户拍板「不想上服务器」）**：stockserver Node 子系统整体迁至 `stock2-dev` 分支继续开发；main 删除 `stockserver/` 目录、首页入口按钮、boot.js 跳转与 app.py `/api/stock2/*` 积分绑定接口。拆后全套回归实测绿（scenario 89/89 + p2 三套 40/40 + 前端 Playwright 23/23 + validate）。背景与恢复方式见 `docs/ISSUES.md` 第六节。

- **小测内容第二波（2026-11-06，用户拍板「4 选项全是真语录」配方量产，已入库 main）**：questions.json 14→**18 题**（q15-q18：抢房/刷积分/人类不能没有五子棋/画猜提需求，上线期素材）；trivia.json 8→**20 题**（t9-t14「语录识人」6 题=4 句真人语录猜主人[替天行道/YFMaple/轻软/DeepSleep/琉璃喵/不系鞋带]，t15-t20「上线特辑」6 题；后陆续增至 26 题，以 data/trivia.json 实际为准）。boot.js 题数文案全改动态、trTitle 称号改按正确率分档（<40% 潜水员/<70% 老群友/<90% 课代表/≥90% 考古学家）。线上是否已吃到以服务器为准。FTS 热拷经验：QQ 运行中拷 group_msg_fts.db 未撕裂（335MB→fts2_clear.db），免退 QQ 可挖新消息。

- 项目细节（历史迭代、解密路线、人物考证）：ZCode 记忆 `group-quiz-project`
- 机器级事实（工具/路径/环境）：`C:\Users\knole\AGENTS.md`
