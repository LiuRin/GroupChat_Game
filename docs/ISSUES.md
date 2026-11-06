# 问题与需求跟踪

> 本项目**唯一**的问题 / 需求待办池。建立：2026-11-05 23:36。
> 入口登记：`docs/INDEX.md`（按任务找路 + 文档地图）、`PROJECT-BRIEF.md`（关键路径）、`docs/ROADMAP.md`（已知遗留节的指针）。
> 本批 I-01～I-03 来源：2026-11-05 23:36 用户（琉小凜）口述登记，**均未复现、未排期、未拍板立项**。
> `docs/ROADMAP.md` 的「已知遗留」三条已并入本表（L-01～L-03），原处保留为历史快照，**状态以本表为准**。

## 怎么用

- 编号 `I-xx`（用户报障 / 新需求）、`L-xx`（2026-11-05 审查遗留）。编号一经分配不复用、不重排。
- 状态流转：`待拍板` → `待办` → `进行中` → `待验证` → `已完成` / `不做`。
  - **新功能一律先 `待拍板`**：`docs/ROADMAP.md`「明确不做」规定，范围外新提议默认不做，要做得先改那条。
- 每条必须写「怎么复现 / 怎么验」，不写结论式空话（沿用 ROADMAP「改这里的规矩」）。
- 推断标 `【推测】`，实测过才写「已验证」并附证据与日期（`RULES.md` §1：没跑过的别写已验证）。
- 真做完 → 本表状态改 `已完成` + 写验收方式，并同步 `docs/ROADMAP.md`（进度变化）；够结论级的再写 `PROJECT-BRIEF.md`（带日期 + 来源）。

---

## 跟踪表

| 编号 | 类型 | 状态 | 标题 | 登记 | 依赖 / 关联 |
|---|---|---|---|---|---|
| **I-01** | bug 组（4 项） | 待验证（b/c/d 已修，a 此前已修；待 iPhone 真机验收） | 扫雷手机端体验：偏大 / 插旗按钮乱跳 / 胜利提示看不见 / iOS Safari 长按插旗 | 用户口述 2026-11-05 23:36 | 与 2026-11-05 22:47「扫雷棋盘自适应」强相关 |
| **I-02** | 需求 | 进行中 | 可更换的个人形象（**不止头像，数据模型要做宽**） | 用户口述 2026-11-05 23:36 | 数据模型/首槽已随 I-04 批次 C 落地（见 I-04 批次 C 记录）；上传自定义图分叉保持待拍板 |
| **I-03** | 需求 | 待验证 | 各对局 / 组队界面显示头像 | 用户口述 2026-11-05 23:36 | I-02 已落地（批次 C）；显示已随 I-04 后续批上线，待用户真机看一眼 |
| **I-04** | 需求（架构重构） | 进行中 | 系统 / 游戏模块隔离：进程内服务面 + 游戏注册表，新游戏零碰系统文件 | 用户提出 2026-11-06，当日拍板开工 | ROADMAP「新一批」UNO / 拼大小 / 农场是注册表首批目标消费者；后续扩展落点见本条详情 |
| **I-05** | bug 组（2 项） | 已完成 | 牌桌首帧空白 / 「谁在行动」丢失（同批做牌桌与首页视觉整理） | 2026-11-06 WorkBuddy UI 调查 | 见下方 I-05 详情；同批含「雀魂麻将 → 璃魂麻将」改名 |
| **I-06** | bug | 已完成 | 手机端横向手牌最左侧一张看不到 | 用户报障 2026-11-06 11:00 | 与 I-05 同批牌桌手牌布局；见下方 I-06 详情 |
| **I-07** | bug | 已完成 | 斗地主局中点「退出房间」再进，自己的手牌没了且无法恢复 | 用户报障 2026-11-06 11:xx | 麻将同款；见下方 I-07 详情 |
| **I-08** | bug | 已完成 | setPool 引用不存在的 #poolHint，boot 整链静默炸掉 | 2026-11-06 WorkBuddy 截图验收时抓出 | 并行批次（抽卡 UP 池）遗留；见下方 I-08 详情 |
| L-01 | 遗留 | 待办 | 你画我猜：对局中进房的人拿不到 token | 2026-11-05 审查（从 ROADMAP 并入） | — |
| L-02 | 遗留 | 待办 | 手速对决：挂机玩家把一轮拖满超时 | 2026-11-05 审查（从 ROADMAP 并入） | — |
| L-03 | 遗留 | 已完成 | `state.json` 测试房间残留 | 2026-11-05 审查（从 ROADMAP 并入） | 2026-11-05 已清空，部署无需再清 |

> I-02 / I-03 属 **ROADMAP「明确不做」里的范围外新提议**，本表只登记、不立项；要做得先由用户拍板并改 ROADMAP 那条。

---

## I-01 · 扫雷手机端体验（4 项）

> **2026-11-06 13:3x 状态更新（WorkBuddy 会话）**：a 已确认由 2026-11-05 22:47「扫雷棋盘自适应」修过（`mnCellPx()/mnFit()` 在），本轮**未重复改动**；b / c / d 已修（纯前端 `index.html`），**待 iPhone 真机验收**——d 的长按用合成 Touch 事件在 headless 验过代码路径（插旗/剩雷递减/抬手不误开），iOS 真实长按行为（系统菜单抑制）仍以真机为准。修法：b = `#mnFlag` 锁 min-width 148px + resize 只认宽度变化（地址栏收展不再触发 `mnFit()` 回流跳动）；c = 结算块 `scrollIntoView` + `.solo-result{scroll-margin-top:74px}` 给 sticky 顶栏让位；d = `.mn-cell` 加 `-webkit-touch-callout:none / touch-action:manipulation` + 500ms touchstart 计时器插旗（touchend 拦合成 click 防误开、contextmenu 对刚长按的格子去重防二次 toggle）。**用户原话（2026-11-05 23:36）**
> 扫雷界面手机端还要优化，界面对手机端不太友好，偏大，点击插旗按钮会乱跳（自适应导致）游戏胜利的提示在棋盘下面，不滑下去不知道。苹果的 safari 手机端对长按插旗有 bug

| 子项 | 现象 | 怎么复现（待真机确认） | 代码定位（`index.html`） |
|---|---|---|---|
| a | 手机端界面偏大、对手机不友好 | 手机 390px 宽打开扫雷视图，看整体留白 / 棋盘占比 / 是否需横滚 | `2219–2237` `mnCellPx()` / `mnFit()`，`2238–2252` `renderMines()` |
| b | 点「插旗模式」按钮会乱跳；**用户判断是自适应导致** | 手机端点 `#mnFlag` 切换插旗态，观察按钮自身与棋盘是否位移；滚动 / 地址栏收起时再点 | `2277–2278` `#mnFlag` 在 `.solo-head`（网格上方），`2285` 点击后文案在「插旗模式」↔「插旗中（点击还原）」间切换；`2237` `window.addEventListener('resize', mnFit)` |
| c | 通关提示在棋盘下面，不滑下去不知道 | 手机端通关一局，不滚动屏幕，看是否看得到胜利提示 | `2282` `#minesStatus` 排在网格之后；`2331–2341` 胜利时 `minesMsg()` 写状态条、`.solo-result` 结果块 `appendChild` 到 `#minesStage` 末尾（网格下方、三个排行榜之前） |
| d | iOS Safari 长按插旗有 bug | iPhone Safari 长按格子，观察是否弹系统菜单 / 放大镜 / 插旗不生效 | `2290–2293` 长按**只绑了 `oncontextmenu`**，没有 touch 事件计时兜底，也没查到 `-webkit-touch-callout:none` / `user-select:none` 的专门处理 |

**【推测】b 的成因（未复现，别当结论）**
1. 手机浏览器滚动 / 地址栏收起会触发 `resize` → `mnFit()` 重算 `--mncell` 与 `grid-template-columns` → 网格整体尺寸变化引起页面回流，按钮与棋盘一起跳。
2. `#mnFlag` 文案切换导致按钮宽度变化，同行 `.solo-head` 布局位移。
两条可能叠加；真机复现时先分别关掉 `resize` 重算与文案切换来定位。

**【推测】d 的成因（未复现）**：iOS Safari 长按默认行为（系统菜单 / 文本选择放大镜）与桌面 `contextmenu` 触发时机不一致，当前实现没有 touchstart/touchend 长按计时器兜底，也没有禁用长按默认行为。

**验收口径（建议，以真机为准）**：390px 宽 + iOS Safari 真机下——无横向溢出；点插旗按钮后按钮与棋盘不位移；通关后胜利信息首屏可见（自动滚动 / 浮层 / toast 任选）；长按格子能稳定插旗且不弹系统菜单；PC 三档（1366 / 1920）无回归。按 `RULES.md` §1 跑自测三件套 + `regress.py --check`。

**关联（排查时先看这个）**：`PROJECT-BRIEF.md` 2026-11-05 22:47「扫雷棋盘自适应」是本轮直接上下文——那次只改 `index.html`、新增 `mnCellPx/mnFit` + resize 重算；a / b 很可能是那次改动在手机端未覆盖或新引入的回归。改前备份 `C:/Users/knole/AppData/Local/Temp/index.html.bak-mines-2243`。
> 部署状态待核：BRIEF 该条记为「未部署」，但 23:05 / 23:06 的大版本上线与推送（见 `.workbuddy/memory/2026-11-05.md`）很可能已把它带上线；**以线上为准**，别拿「未部署」当结论。

---

## I-02 · 可更换的个人形象（不止头像，做宽）

**用户原话（2026-11-05 23:36）**
> 要能换头像，这里要考虑做宽一点，可以换到东西不止是头像，可能还会增加别的

**关键设计约束（用户明确拍板的意图，实现时不得简化）**
- **不要把数据模型写死成单个 `avatar` 字段。** 按「外观槽位 / 装扮位」建模（`appearance` 或 `cosmetics` 下按 slot 存），后续可无痛扩展：头像框、名片背景、聊天气泡、称号样式、牌桌桌布等。
- 即"换头像"只是第一个槽位，不是全部需求。字段命名、接口参数、前端组件都要留扩展位。

**现状（2026-11-05 23:36 查证）**
- 现在**没有独立头像数据**：首页 `renderMyCard()`（`index.html:3299`）拿图鉴贴纸当头像，无贴纸时显示昵称首字；`state.json` 的 pass 记录里没有头像字段。
- 改造面：`state.json` pass 结构（新增字段必须用 `setdefault` 补默认值，`RULES.md` §5）、`/api/pass/profile`、`view-profile` 页、首页「我的小档案」卡、贴纸图鉴。
- **决策分叉（待拍板）**：① 只允许从已有 38 张贴纸里选 → 零新增静态资源、改动最小；② 允许上传自定义图片 → 新增静态目录必须登记 `STATIC_EXACT` / `STATIC_DIRS`（`RULES.md` §3），还要做文件类型 / 大小校验与存储位置，工作量明显更大。

**状态**：待拍板（范围外新需求，见 ROADMAP「明确不做」）。
**验收口径**：拍板后补齐（至少覆盖：换装后首页 / 档案页 / 对局位一致，匿名与老通行证有兜底，不改 `SECRET`、不动现有积分图鉴）。

---

## I-03 · 各对局与组队界面显示头像

**用户原话（2026-11-05 23:36）**
> 各个对局和组队要能显示头像

**现状（2026-11-05 23:36 查证）**：所有玩家位**只渲染名字**——
- 五子棋座位条 `.g-players`（`index.html:1826–1828`，取 `blackName` / `whiteName`）
- 手速对决 / 你画我猜走 `roomPlayersHtml(st.players, …)`（`2832` / `3036`）
- 谁是卧底直接遍历 `st.players` 出名字（`2669–2706`）
- 房间大厅 `/api/rooms` 返回的是名字（`app.py`，2026-11-05 22:33 那轮按 `blackName/whiteName` 修正过人数）

**范围**：五子棋、手速对决、谁是卧底、你画我猜、房间大厅 / 组队列表；战报与积分榜是否带头像待定；ROADMAP「牌桌批」的斗地主 / 麻将牌桌属后续新增，设计时预留位。

**依赖**：I-02 先落数据模型与"按 pid 取外观"的接口；I-03 只负责读取 + 展示，不自己造一套头像逻辑。

**实现注意**
- 头像随各游戏 `view` 由服务端下发（在 view 里补字段），别让前端再发一批请求。
- 匿名玩家 / 未设置外观的要有兜底（昵称首字或默认贴纸），别出现破图。
- `esc()` 是既有 XSS 防线；图片 URL 走白名单，不接受前端直传任意 URL。

**状态**：待拍板（范围外新需求，且依赖 I-02）。
**验收口径**：拍板后补齐（至少：四个现有对局 + 房间大厅逐处截图核对，匿名兜底，`regress.py --check` 基线对比——view 多字段会引起基线 diff，要确认只有预期那几条变化）。

---

## I-04 · 系统 / 游戏模块隔离（架构重构）

**用户原话（2026-11-06）**
> 把用户资料、连接、定时器、通知消息那些划到系统模块，暴露 API 接口，后续新加的游戏都是模块化，只调用系统模块的 API 接入，把系统和游戏隔离开——这样开发游戏或者改系统框架，可以多个 agent 一起干。要解决的就是**开发不要每次都去动同一个系统文件**的问题。

**拍板记录（2026-11-06，用户三选三 + 开工令）**
1. **进程内模块 API，不拆 HTTP 微服务**。理由（已与用户对齐）：契约稳定靠接口签名 + import 卫生检查 + regress 基线，不靠进程边界；`with LOCK: load_state()→改→save_state()` 单锁读改写是单进程模型，跨进程锁失效会出现丢更新竞态（麻将 1~2s 轮询下致命）；两进程新增启停 / 端口 / 服务间故障模式，regress 得编排双进程。facade 设计成**以后可换远程**（方法换 HTTP 实现，游戏代码不动）。
2. **内联老游戏**（五子棋 / 手速对决 / 卧底 / 画猜 / 小测 / 抽卡路由）**搬迁随迭代**，本重构不动。
3. **前端拆分随迭代**，本重构不动 index.html 既有区块；但**新游戏前端**起手就用「独立 JS 文件 + index.html 一小节」，不再往单文件深处堆。

**目标（成功标准）**：加一个新游戏，后端 = 新增 1 个 `gq/games/xxx.py`（自注册），**零编辑** app.py / gq 系统文件；前端 = 独立 JS 文件 + index.html 挂载一小节。系统改造（换框架 / 改存储）时游戏模块不改一行。

**现状查证（2026-11-06，已验证，定位均实测）**
- 系统层雏形已在：`gq/{auth,store,points,playlog}.py` 就是系统模块，游戏已只 import 这些 + `gq.games`，无一处 import app.py。
- 耦合点①：**共享房基建住在 app.py**——`game_rooms`/`all_taken_codes`/`alloc_code`/`shared_ttl`/`shared_expired`/`clean_game_rooms`/`live_shared_room`/`last_active_token`/`resume_player`（`app.py:383–493`）+ `MAX_NAME` 等常量。游戏路由必须写进 app.py if-chain 才用得上它们（import app.py 会循环依赖），这是 if-chain 膨胀的结构性原因。
- 耦合点②：路由 if-chain 80+ 分支全在 app.py（`app.py:853–2990`），新游戏要插 6~10 个分支 + GET state 分支 + tick 调用（`app.py:1036/1055`）+ 榜单分支（`app.py:1088`）。
- 耦合点③：段位表 / tier 函数中央堆在 `gq/points.py:60–66,218–264`，`ACH_DEFS` 中央一张表；抽卡常量（RATES/GACHA_COST/DUPE_REFUND）在 app.py 顶部常量区（docs/INDEX.md 自己记载「调抽卡概率 → app.py 顶部常量区」）。
- 在线心跳 PRESENCE 及 helpers 在 `gq/games/__init__.py`（轮询即心跳，内存态），留原地——属游戏共享层，系统层收编无收益。

**批次 A（2026-11-06 开工，本条当前范围）**
- A1 共享房基建收编 `gq/rooms.py`（纯搬家，行为零变化，regress 基线不许漂移）。
- A2 `gq/registry.py` 游戏注册表：游戏模块自带路由表 + tick + view + 段位声明，import 时自注册；app.py 的 `/api/` 兜底分发改为查表。**设计必须兼容农场形态**（无房间无 tick 的纯路由游戏），不许把「房间游戏」写死进注册表协议。
- A3 ddz / mj 路由 + state 端点迁入各自模块（registry 首批消费者，回包仍走既有 `handler` 约定，与 mem/mn/hb 一致）。
- A5 import 卫生检查进 `validate.py`：`gq/games/*` 只准 import 系统层白名单（gq.auth/store/points/playlog/rooms/registry + gq.games 包内 + stdlib + vendored mahjong），禁止 import app.py。
- A6 契约文档 `docs/SYSTEM.md`（模块清单 / 准入约定 / 注册表用法 / 白名单）+ INDEX.md 收录。
- 验收：`regress.py --check` 158 条零漂移 + py_compile 全家 + validate 全绿 + ddz/mj 真实开房出牌流抽查。

**批次 A 落地记录（2026-11-06，已验收）**
- 变更面：`gq/rooms.py`（连接 + 房间基建 + 牌桌路由壳，约 300 行）、`gq/registry.py`（注册表）、`gq/games/__init__.py`（变 shim）、ddz/mj 各迁入路由 + `register()`、app.py **3017 → 2640 行**、validate.py 增「架构卫生」节、docs/SYSTEM.md 新建。
- app.py 用 pkgutil 扫描 `gq.games` 包：新游戏落文件即注册，**app.py 零编辑**（INDEX.md「加一个新游戏」行已指路）。
- 验收证据（2026-11-06 实测）：`regress.py --check` 158 条全对零漂移；`validate.py` 全绿含新「架构卫生」（负向自测：探针文件 `import app` 被正确拦截）；py_compile 全家通过；隔离实例实流 14/14（ddz 三人建房→进房→开局→叫分→出牌→非法牌拒→陌生 token 404，mj 四人开局→庄家摸打，大厅覆盖 ddz/mj）。
- **实流抽查抓到 regress 盲区一处**：`shared_room_shell` 内层路由函数与外层参数同名 `start` 遮蔽成递归——基线里 `/api/ddz/start` 从无活房只见过 404，形状对不上这种错。已修（参数更名 `start_fn`），教训记入 shell docstring：**批次 A 后凡走注册表的新路由，验收必须带一条活房实流，不能只看 regress 基线**。
- 遗留小项：验收冒烟曾在真目录起过实例，真 state.json 留了 2 个空大厅房（ddz/mj 各一），大厅 TTL 10 分钟自清，无需手工处理；8787 生产进程仍是重构前代码，**下次部署需重启**。

**批次 B 落地记录（2026-11-06，已验收）**
- gomoku/duel/spy/draw 全部迁入 `gq/games/` 并 register()（含此前不为人知的独立路由块 `/api/spy/start·again`、`/api/draw/start·next`——它们不在 regress API_PATHS 里，是搬迁时 grep 残留引用抓出来的）；app.py **2640 → 1242 行**，系统路由与游戏彻底分家。
- **教训（重要）**：spy.py 迁入后 regress 163 条全绿，但实流 `/api/spy/start` 即崩（漏 import `load_words`/`random`）——**基线没覆盖的路径，形状对比天然失明，迁出后必须实流补测**。这批已把 4 条盲区路径补进 API_PATHS，基线 158→163 条。
- 实流 6/6：gomoku/duel/spy/draw create + spy start/again + draw start/next。

**批次 C 落地记录（2026-11-06，已验收）**
- **段位注册制**：6 组 TIERS+tier fn 从 points.py 随游戏迁入各模块，`register(tier_fn=...)`，`tiers_view`/榜单查表聚合（rx 留守 points，无独立模块）。
- **抽卡配置化**：`data/gacha.json`（概率/价格/重复返分/池成员）+ `gq/gacha.py` 引擎；`/api/gacha/draw` 支持 `pool` 参数（缺省 base，行为零变化）；**加卡池 = 配置加一节**，引擎不动。新池内容方向待用户拍板（登记见 ROADMAP「新一批」备注）。
- **外观槽位（I-02 首槽落地）**：pass 记录 `cosmetics` 槽位表（`APPEARANCE_SLOTS=("avatar",)`，模型按槽开放）、`/api/pass/appearance`（只收已拥有贴纸——I-02 决策分叉①，上传图②保持待拍板）、profile/pub 带 `cosmetics`、图鉴页点贴纸「设为头像/摘下」、首页小档案与档案页读头像。**形状变化：profile/pub 加 cosmetics 字段，基线已 --force 重存（163 条）。**
- **`points.transfer`**：积分转移原语（守恒搬运，不抽水不限额——护栏是炸金花的 ⚖ 拍板项，套在调用处）。
- 验收：regress 163 条全对 + validate 全绿 + py_compile 全家 + 隔离实流 10/10（profile/tiers 键全/十连/未知池拒/设摘头像/未知槽拒/pub/榜）+ 前端 JS 语法过；**实流又抓出 regress 盲区一处**（`tiers_view` 作用域错——基线 profile 只打 403 路径，带凭证的 profile 从未被基线覆盖，已修）。

**批次 B / C（随迭代，未排期）**
- B：内联老游戏逐个搬 `gq/games/`（一个游戏一批，regress 罩着）。
- C：外观槽位 cosmetics（对接 I-02）、抽卡卡池配置化（data/ 驱动多卡池）、成就 / 段位注册制（游戏自带声明、系统聚合）、积分转移接口（拼大小下注的前置）、ctx 回包对象替代裸 handler。

**风险与对策**
- app.py 大 diff 与并行改动冲突：2026-11-06 窗口期无其他 agent 在跑（已确认），批次 A 一次落地；以后动共享文件的批次照此办理「重构窗口」。
- 基线漂移：纯搬家批不许改任何响应形状，`--check` 全对才算落地；功能批改形状时谁改谁 `--save`。
- 注册表过度设计：只做「路由表 + 自注册」，不做配置文件 / 插件 DSL；一个游戏 = 一个 py 文件。

**验收口径**：见批次 A 验收行。落地后在 PROJECT-BRIEF.md 记一笔（带日期来源），ROADMAP「明确不做」补第四拍。

---

## I-05 · 牌桌首帧空白 / 「谁在行动」丢失（2026-11-06，已修复）

**怎么复现（改前）**：造一桌**已开局**的斗地主 / 麻将，不经过大厅，直接用持有房间 token 的会话**刷新页面 / 中途进房**（首帧 `status` 就是 `playing`）。

- 斗地主：`ddzRender()` 在 `host.innerHTML=html` **之前**就执行 `$('dTurn').innerHTML=...`；`#dTurn` 只存在于尚未写入的字符串里，DOM 中不存在 → `TypeError` → 渲染中断 → `#ddzGame` 永远为空（实测 `innerHTML.length === 0`）。只有「先进大厅再点开局」的路径因为旧 DOM 残留 `#dTurn` 才碰巧不报错，所以之前的浏览器全链路实测没抓到。
- 麻将：`mjRender()` 的 `var mTurnEl=$('mTurn')` 拿到 null，`mjTurn()` 有守卫不抛错，但「XX 行动中」这行首帧**不显示**。

**怎么修**：两个渲染函数都改成「先把 turn 文本算成字符串，随其余内容一次性拼进 HTML」，去掉对未插入 DOM 节点的查询。同批把牌桌重排成一张台面（对手区三列并排、行动条主次、手牌局部横滚），补上叫分阶段只读手牌与 0 张牌时的禁用态。**零接口改动**，只改 `index.html`。

**10:5x 追加**：用户反馈「PC 大屏扑克牌显小」，实测属实（1024→2560 牌恒 `52×74px`，面板 718→1238px，占比 116%→67%），新增 `ddzFit()` 按可用宽度反解牌宽，牌高 / 叠放步长 / 角标字号同比缩放；改后 1366 `64×91`、1920+ `72×102`。详见 `PROJECT-BRIEF.md` 同日条目。麻将手牌仍写死 `44×60`，同款问题**未动**。

**怎么验（2026-11-06 实测，隔离实例 8811 + Chrome headless）**：

- 直接以 playing 状态首帧进房：`#ddzGame.innerHTML.length` **0 → 2322**；「轮到谁」从空字符串 → 「阿一 出牌中 · 25s」/「小凜 行动中 · 17s」。
- 点牌链路：麻将点手牌 → `打 3万` 由 disabled 变 enabled；斗地主点手牌 → `出牌（1 张）`。
- 首页描述截断 **10/15 → 0/15**；麻将对手区 3 个 `1150×87` 空框（约 261px）→ 三列并排共 **46px**；1366 / 500 CSS px 均无页面横向溢出。
- `validate.py` 全绿、`regress.py --check` 全对、py_compile 与三段内联 JS `node --check` 全过。
- **未做**：真机 390px 物理触控、读屏、iOS Safari（headless Chrome 最小窗口 = 500 CSS px，窄屏档按 500 验证，不冒充 390 实测）。

**关联**：同批把「雀魂麻将」改名「璃魂麻将」，见 ROADMAP「牌桌批」抬头；`data/personalities.json` 的「雀魂」是群聊实录原文、指真实游戏，按题库可追溯规矩未改。

---

## I-06 · 手机端手牌最左侧一张看不到（2026-11-06，已修复）

**用户原话（2026-11-06 11:00）**
> 手机端的滑动有点问题，最左侧的牌看不到

**怎么复现**：手机打开斗地主或璃魂麻将的对局，手牌超出容器宽度后左右滑动，最左边第一张始终看不到、也点不到。

**根因（已验证）**：`.pcards` 与 `.mhand` 都是 `display:flex; justify-content:center; overflow-x:auto`。flex 内容超出容器时会**向左右两侧同时溢出**，而滚动区 `scrollLeft >= 0`，左侧溢出部分不在可滚动范围内。500 CSS px 实测第一张牌相对容器左边缘：斗地主 **-176px**、麻将 **-79px**，此时 `scrollLeft` 已是 0。

**怎么修**：改 `justify-content:flex-start`，首元素 `margin-left:auto` / 尾元素 `margin-right:auto`。剩余空间为正时两端 auto 平分 → 视觉仍居中；剩余为负时 auto 归零 → 内容从左边缘开始，滚动区覆盖完整内容。零 DOM、零接口改动。

**怎么验（2026-11-06 实测，隔离实例 8811 + Chrome headless）**：改后 500 下 `firstLeft` 斗地主 **+4**、麻将 **+2**（完整可见）；斗地主 `scrollWidth 757 > clientWidth 399`，可向右滚到最后一张；1366 首末留白 51/51、1920 10/10（仍居中且不产生滚动）；页面 `scrollW 489 < vw 504` 无横向溢出。窄屏点最左一张牌 → 斗地主 `出牌（1 张）`、麻将 `打 1万` 按钮启用。`validate.py` 全绿、`regress.py --check` 163/163、三段内联 JS `node --check` 全过。**未做**：真机 390 触控与 iOS Safari（headless Chrome 最小窗口 500 CSS px）。

---

## I-07 · 牌桌局中退出后手牌丢失、无法恢复（2026-11-06，已修）

**用户报障**：斗地主「点退出房间，再进来，自己的牌就没了，而且也无法恢复」。麻将共用同一套房间壳与前端写法，同款。

**怎么复现（2026-11-06，隔离实例 8812 跑完整 HTTP 流程，改前实测）**：开 3 人房 → 开局 → 叫 3 分进 `playing` → 该座位 20 张手牌 → `POST /api/room/leave {game:'ddz', room, token}` → 大厅填房号 + 名字重进。结果：

| 步骤 | 改前结果 |
|---|---|
| 退出前 | `you.hand` **20 张**、`isTurn` 正常 |
| 点退出（active） | 服务端只把座位标 `left`，**手牌数据仍在**（旧 token 查还看到牌） |
| 前端清 token 后重进 | `{"spectator":true}`、view 无 `you`，**牌没了** |
| 带原 token 重进 | **仍判观战**；且观战响应不带 `token` |
| 前端 `DDZ.token = d.token` | 写成 `undefined` 再存盘，**连原 token 一起丢 → 彻底无法恢复** |

**根因（两层叠加，缺一不可）**：
1. **服务端**：`gq/rooms.py::shared_room_shell.join` 对 `is_gone(me)` 为真的老座位一律回观战。`/api/room/leave` 默认 `mode=active` 不给宽限，`grace_until` 缺失 → `is_gone()` 立即为真。于是座位被永久卡成「只会被 `ddz_tick` / `mj_tick` 代打的幽灵」。本壳**只服务 ddz/mj**（spy/draw/duel 各有自己的 join），固定座位牌桌局中无法补人，手牌又跟着座位存在 `room["hands"]`，这个语义本身就不合理。
2. **前端**：退出时 `DDZ.room=null; DDZ.token=null; ddzSave()` 把唯一凭证扔了；`ddzJoin` 又把观战响应里不存在的 `d.token` 写成 `undefined` 存盘。

**怎么修**：
- 服务端只改 `gq/rooms.py`（**不动 `app.py`**，避开并行会话）：`resume_player(..., force=False)` 加 `force` 参数；`shared_room_shell.join` 在 `status=='playing' && phase!='over'` 时允许 `force=True` 续坐，清掉 `left`/`left_at`/`grace_until`，房主位由既有 `was_host` 机制交还。`phase=over` / 非 playing / 无 token 的路人**保持原观战语义**；真正清座仍由 `start()` 的「再来一局」按 `left` 位处理，不留幽灵行。**零接口形状改动**。
- 前端只改 `index.html` 的 ddz/mj：局中「退出房间」按钮改名「暂离牌桌」，leave 走 `mode:'passive'`（保房主位），把 `room/token/name` 写进 `gq-{game}-away`，**只清 `room` 不清 `token`**；大厅新增琥珀色横幅「回到牌桌 / 放弃座位」；`join` 回包守 `d.token||null`；`create/join` 换桌时给旧座位补一次真离场。spy/draw/duel/gomoku 语义完全未动。

**怎么验（2026-11-06 实测）**：
- HTTP 层 `verify_fix.py` **16/16 PASS**：active 退出后带原 token 重进 → 非观战、**20 张手牌逐张一致**、`left` 位清除、视图座位恢复在线；passive 暂离且把 `grace_until` 手工改成 0（模拟离开超过 60s）→ 仍可续坐、房主位恢复、`was_host` 已消费；`phase=over` 不复活座位；无 token 路人仍观战；麻将同款 13 张手牌恢复；`force=False/True` 单元行为符合预期。
- 浏览器全链路（Chrome headless，1366）：种真房间 → 点「暂离牌桌」→ 大厅横幅/放弃按钮/表单都在、`room=null` 而 `token` 保留、away 记录落盘 → 点「回到牌桌」→ 斗地主 `hand 17→17 / you 17`、麻将 `hand 14→14 / you 13`，away 记录清空，**JS 错误 0**。
- `validate.py` 全绿、`regress.py --check` **164/164**、`py_compile` 与三段内联 JS `node --check` 全过。

**边界 / 没做的**：已经用旧版前端丢过 token 的历史座位无法找回（token 是唯一凭证，不做按名字认领，避免冒领）；未提交 git、未部署；真机触控与 iOS Safari 未实测。

---

## I-08 · setPool 引用不存在的 #poolHint，boot 整链炸掉（2026-11-06，已修）

**怎么发现**：WorkBuddy 会话做「字符画全宽铺底 + header 倒计时进度条」时，隔离实例截图发现首页侧栏/feed 全空、header 日期不更新——boot 的 `Promise.all(...).then` 在 `setPool(GPOOL)`（index.html `if(POOLS) setPool(GPOOL)`）处抛 `TypeError: Cannot set properties of null (setting 'textContent')`，被 `.catch` 吞掉，`loadOwned/quizHome/renderR/renderFoot/renderDex/gInit/renderRooms/passBoot` 全部没有执行。**症状是"首页大部分动态区域静默失效"，不是报错弹窗，很容易漏。**

**根因**：`setPool()` 写 `$('poolHint').textContent`，但标记里只有 `poolChips` / `poolPreview`，`#poolHint` 元素不存在（UP 池批次的标记与 JS 不同步）。任何一次 boot（每次刷新）都必炸。

**修法（最小侵入，2026-11-06）**：`setPool` 里 poolHint 改判空守卫（`var ph=$('poolHint'); if(ph) ph.textContent=hint;`），hint 文案暂不显示（标记里本来就没有这个元素），不动并行批次的结构。

**怎么验**：隔离实例（8893）Chrome headless 1366/1920/500 实测：boot 正常走完、侧栏档案/房间/积分榜渲染、header「第 N / 30 天」更新；`regress.py --check` 164/164、`validate.py` 全绿、py_compile / 内联 JS 语法 / HTML 配平全过。

**教训**：`.catch(function(e){ $('quizMain').innerHTML=... })` 的兜底把 boot 全灭变成"看不见的静默失败"——下次批量改前端后，至少用一次 headless 截图确认动态区（侧栏/feed）真的渲染了，别只看接口回归。

---

## L-01 ～ L-03 · 历史遗留（从 ROADMAP 并入）

> 这三条是 2026-11-05 审查记下、**没有全部回头复核**的小项。真要动，先复现再改。
> `docs/ROADMAP.md`「已知遗留」保留同样文字作历史快照，**状态只在本表改**。

- **L-01**（待办）你画我猜：对局中进房的人拿不到 token → 只能观战不能猜。复现：开一局画猜，中途用第二个人进房，看能否提交猜测。备注：可能是设计边界，不是 bug，先确认再决定改不改。
- **L-02**（待办）手速对决：挂机玩家会把一轮拖满超时。复现：两人开局，一方不动，观察本轮是否必须等满超时才结算。
- **L-03**（已完成）`state.json` 里有测试房间残留 → **2026-11-05 已清空**，`gomoku/draw/spy/duel` 的 `rooms` 全为 0，部署时无需再清。

---

## 待拍板清单

| 编号 | 要拍什么 |
|---|---|
| I-01 | 是否纳入当前批次、以及要不要为此解一次手机端适配（本条是 bug，不涉及「明确不做」，可直接排期） |
| I-02 | 是否立项；若立项，走「只从贴纸里选」还是「允许上传自定义图片」；外观槽位怎么命名 |
| I-03 | 是否立项（依赖 I-02）；显示范围是否含积分榜 / 战报 / 未来牌桌 |
