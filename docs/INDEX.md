# 索引

> 一份总目录：**想知道某个东西在哪**，从这里查。
> 维护规则：新增文件必须在这里登记一行；行号会漂移，**按函数名搜索**比按行号点更靠得住。

## 一、按任务找路

| 我想…… | 去哪 |
|---|---|
| 跑起来看看 | `python app.py` → http://127.0.0.1:8787/?k=<ACCESS_CODE>（真值配在 env / `gq/secrets_local.py`，仓库只有占位符，见 README 快速开始）；Windows 也可以直接双击 `start.cmd` |
| 改一道题 / 换一张卡 | `data/questions.json` / `data/personalities.json` → 跑 `validate.py` → **重启服务** |
| 加一张表情包 | `data/stickers.json` 加一条 + 放一张 webp 到 `stickers/` → **重启服务**（现 151 张） |
| 开新卡池 / 调 UP 概率 | `data/gacha.json` 的 `pools` 加一节（`cards` 可按稀有度锁池，如 up1 的 SSR=头像组）→ **重启服务** |
| 调卡池 / 抽卡概率 / 价格 / 重复返分 | `data/gacha.json`（**重启生效**），引擎 `gq/gacha.py`；加卡池 = 配置加一节，代码零改动 |
| 换头像 / 外观装扮 | 数据模型 = pass 记录 `cosmetics` 槽位（`gq/points.py` `APPEARANCE_SLOTS`），接口 `/api/pass/appearance`，入口在图鉴页点已拥有的贴纸 |
| 改进站口令 | env `GQ_ACCESS_CODE` / 部署机 `gq/secrets_local.py`（仓库的 `gq/auth.py` 只有占位符与三级回退；SECRET / GATE_SIG 派生也都在 `gq/auth.py`） |
| 加前端新静态文件（图/字体/新 json） | `app.py` 的 `STATIC_EXACT` / `STATIC_DIRS` / `STATIC_DATA` —— 不登记就是 404 |
| 找某个接口实现 | `app.py` 里搜 `if path == "/api/xxx"`（系统端点显式分支）；**全部游戏路由**走注册表分发，在各自 `gq/games/*.py`——见 [SYSTEM.md](SYSTEM.md) |
| 加一个新游戏 | `gq/games/` 落一个 py 文件 + 模块底部 `register()`（app.py 零编辑），多人牌桌直接领用 `gq.rooms.shared_room_shell`——协议见 [SYSTEM.md](SYSTEM.md) |
| 设计/修改界面、交互、视觉或文案；新增页面、游戏、功能 | [DESIGN.md](DESIGN.md)（全站 UI / 交互设计指南，**开工前必读**；含新功能设计与验收清单） |
| 管理员发积分 / 重置密码 / 查数据 | 账本写操作仍要「停服 → `ops.py` → 起服」；维护开关已在线化，手册见 [OPS.md](OPS.md) |
| **某游戏临时下线 / 计划更新** | 运行中直接 `ops.py maint <game> on [原因]`（默认 entry：只拦进入/开新局，进行中的局可打完；紧急止血加 `--hard` 全拦）；恢复 `ops.py maint <game> off`。排干流程与边界见 [OPS.md](OPS.md)「维护开关与排干式发布」 |
| **月底出一份用户活动统计**（总局数/人均/玩法分布/活跃榜/每日曲线） | `python tools/monthly_report.py --top 30 --csv _backup/report-202612`，口径与坑见 [OPS.md](OPS.md) 第六节 |
| 看谁在扫端口 / 爆破 | `python3 ops.py scan`（读根目录 `access.log`，运行中随时看），见 [OPS.md](OPS.md) |
| 查某个字段什么含义 | `docs/DATA.md` |
| 查聊天记录原文 / 统计素材 | `资料/聊天记录导出-2026-11-05/`（`fts_group.jsonl` 全文搜索） |
| 找原始表情包原图 | `资料/群友表情包/`（开源版 `src` 已中性化，不再指向这里的文件名） |
| 部署上线 | `docs/DEPLOY.md`（怎么传、怎么起、怎么冒烟） |
| **服务器是什么配置 / 两台实例差在哪 / 端口和目录布局 / 换机清单** | [SERVER.md](SERVER.md)（机器档案：规格·目录·端口·依赖·容量·隐患） |
| 看全站 UX 审计（10 份分游戏评审合并总表，149 条按根因去重） | `docs/archive/AUDIT-ux-20261107.md`（已归档；修复结论已吸收进 ISSUES §七，活口在 §四遗留并池） |

---

## 二、代码地图

### `app.py`（服务端入口；游戏逻辑已迁 `gq/games/*.py`，行数看 `wc -l app.py`）

| 区域 | 函数（按名搜，行号会漂） | 内容 |
|---|---|---|
| 常量与配置 | 文件头 | 静态白名单 `STATIC_EXACT/STATIC_DIRS/STATIC_DATA/VENDOR_SUB_EXTS`（vendor 子目录只放行 .svg/.js，rapfi 引擎与权重不对外）；**`SECRET` / `ACCESS_CODE` / 鉴权常量在 `gq/auth.py`** |
| 启动缓存 | 文件头 | `VALID_CARDS` `QUESTIONS_DATA` `STICKER_DATA` 等只在进程启动读一次——**改任何 `data/*.json` 必须重启**（例外：`spy_words.json` / `draw_words.json` 每次开局重读） |
| 门禁与防爆破 | `scan_note` `scan_count_ok` `too_soon` | access.log JSONL（5MB 单代轮转）、口令爆破计数、操作频控 |
| 注册 / 接入流 | `_needs_registration` `_token_pid` `_reg_gate` `_join_seats` | 昵称注册闸、令牌↔pass 绑定、座位接入 |
| 维护开关 | `_maint_check` | 两档：entry 只拦进入/开新局（进行中局可打完）、hard 整局全拦；见 [OPS.md](OPS.md) |
| 小测判卷与通行证结算 | `grade_quiz` `quiz_done_accounting` `pass_boot_accounting` | 服务端权威判卷、过关结算 |
| 榜单 / 战报 / 公告 | `ranked` `board_view` `public_feed` `notice_list` `plays_stats` `social_stats` `admin_pids` | 排行视图、全站战报、官方公告（管理员白名单 `data/admins.json`） |
| 段位 | `_game_tier` `tiers_view` | 各游戏段位统一出口（阈值本体在 `gq/points.py`） |
| 状态读写 | **`gq/store.py`**：`normalize` `load_state` `save_state` 等 | 并发重试 + 线程唯一 tmp 名，别改 |
| 积分 / 生涯 / 成就 | **`gq/points.py`**：`grant_repeat` `grant_daily` `grant_solo` `soft_amount` `curve_award` `st_inc` `pass_display` `check_ach` `add_report` + 五套 `*_tier` | 阈值 + 0.3 软衰减（R2）、终身统计、成就、段位阈值 |
| 全站经济账目 | **`gq/economy.py`**：`record` | 积分流量按日和来源聚合，与业务余额同次保存 |
| 多游戏共享房间 | **`gq/rooms.py`**（I-04 批次 A 上移）：`game_rooms` `all_taken_codes` `alloc_code` `clean_game_rooms` `find_player` `beat` `prune_members` `resume_player` `settle_shared_room` + 牌桌路由壳 `shared_room_shell` | 跨游戏房号去重、过期清理、心跳、断线宽限；`app.py` 只 import 使用 |
| 游戏模块 | `gq/games/*.py` | 一个游戏一个文件，模块底部 `register()` 自注册（`gq/registry.py`）；`app.py` 只剩系统路由。辨析：`gomoku_ai.py`=rapfi 引擎子进程封装，`gomokuai.py`=五子棋人机会话模块，只差一个下划线 |
| HTTP 层 | `class Handler` | `do_GET` / `do_POST` 的 if 链：系统端点显式分支 + 注册表分发兜底 |

### 前端（`index.html` 壳 + `js/` ES 模块，零构建）

**改动前先读 [ARCHITECTURE.md](ARCHITECTURE.md)（架构与多 agent 修改守则）**。文件职责：

| 文件 | 职责 | 什么时候动它 |
|---|---|---|
| `index.html` | head + CSS + 视图容器 + 两个 module 引用，**无业务 JS** | 加视图容器 / 改样式（CSS 全在这里，~920 行）；**加首页入口卡前必读 CSS「首页配色 v3」注释块**——卡色是推导光谱不是手挑色：步长 = 360°÷全页卡数、`--h0` 组间链式重推、`nth-child --i` 梯子要补到最大组卡数，规程与 18 色清单见 BRIEF 2026-11-12 v3.1 条 |
| `js/store.js` | 共享状态 `S` 对象（view/PASS/PTS/数据列表/留言板交互态/常量） | 加跨模块共享字段时 |
| `js/core.js` | `$` `esc` `tpl`（插值默认转义）/`raw`/`toast` | 加全站基础工具时 |
| `js/ui.js` | **全站共享反馈层**：Toast（语义类型/同类去重/最多 3 条/`role=status`）、站内确认弹窗（焦点约束、Escape、锁滚、提交中防重复、失败行内错误）、行内错误与按钮 loading 态 | 改 Toast / Dialog / 行内反馈时；游戏专属交互别塞这里（`core.js` 的 toast 家族反向委托本文件，旧调用点零改动） |
| `js/http.js` | KINV 存取自愈 / `gjson`（gate-aware）/ `apiPost` | 改请求层时 |
| `js/boot.js` | 应用主体：`showView` 路由 + 小测/留言板/图鉴/红包 + 未拆游戏逻辑 | **多 agent 冲突面**——只加 import 行和 showView 分支，别大改 |
| `js/draw.js` | 画猜：私有会话、画布、选词、串行笔画与轮询；boot 通过 hook 刷新积分 | 修画猜时 |
| `js/farm.js` | 异步农场：地块、邻居、个人记录、榜单及请求结果对账 | 修改农场页面与交互时 |
| `js/num.js` | 验证码记忆：局次、展示与过场定时器、渲染和交卷 | 修验证码记忆时 |
| `js/solo.js` | 单人请求、生命显示、榜单和结算展示 | 改单人共用行为时 |
| `js/room.js` | 共享房壳前端：房间请求/座次条/邀请/暂离回桌/安全轮询（spy/draw/duel/ddz/mj/gomoku 六游戏共用） | 改牌桌共用行为时 |
| `js/notice.js` | 官方公告 / bug 汇报（复用留言板模型，管理员白名单 `data/admins.json`） | 改公告/报障时 |
| `js/achfx.js` | 成就解锁揭幕：profile 全量 ach 与 localStorage「已见集」做差，不碰后端协议 | 改成就弹幕时 |
| `js/cover.js` | 全站游戏封面（纯展示层，往 view-head 插 .cv，色相沿用首页光谱）；2026-11-15 起分「首次完整封面 / 回访与手机紧凑条 `.cv-mini`（可展开）」两态，`gq-cv-seen` 记已访问、`gq-view` 事件驱动 | 改封面视觉时 |
| `js/<game>.js` | 已拆分的游戏（bug 驱动逐个外拆，见 ARCHITECTURE「修 bug 先拆分」规则） | 改该游戏的一切 |

行号不写进表——**按函数名搜索**（`gApply` 里颜色以服务端 `you` 为准；`drwPostStroke` 是串行队列别改并发；`esc()` 是 XSS 防线，新渲染代码用 `tpl` 模板）。

### P2 行为回归

| 文件 | 覆盖范围 |
| --- | --- |
| `tests/scenario_tests.py` | 原有场景、逐抽保底、周榜过滤及日志隔离（测试底座：`Srv`/`rec`/`patch` 都在这） |
| `tests/p2_access_tests.py` | 连连看/手速入座、五子棋接盘注册、维护开关、满员后的共享离场及七类单人 token；伪造/跨游戏/已消费/未注册 token 拒绝 |
| `tests/p2_economy_tests.py` | 连连看跨天和零分结算、炒股初始化与最高资产保存 |
| `tests/farm_core_tests.py` / `tests/farm_http_tests.py` / `tests/farm_frontend_tests.py` / `tests/econ_sim_tests.py` | 农场规则、隔离 HTTP 与维护退款、浏览器交互、经济模拟口径 |
| `tests/economy_ledger_tests.py` / `tests/econ_report_tests.py` | 全站积分账目与经济报告口径、缺失数据处理 |
| `tests/p2_rules_tests.py` | 扫雷免猜、画猜战报、麻将四风连打与立直 |
| `tests/p2_frontend_tests.py` | 注册取消、邀请、验证码/扫雷、首页重试、boot 500/退出、自选按钮、弹球整局时钟与肉鸽减弱动效出牌/终局/进店（测试环境需 Playwright，已有 Chrome 可设 `P2_BROWSER_CHANNEL=chrome`） |
| `tests/gomokuai_tests.py` | 五子棋人机：bot 行为、押注流、奖励结算、AI 补踢、rapfi 冒烟 |
| `gq/games/liar.py` + `js/liar.js` | 骗子酒馆经典扑克牌：服务端规则与私密视图、前端独立牌桌 |
| `tests/liar_tests.py` | 骗子酒馆规则、2/3/4 人完整模拟、隐私、鉴权与隔离 HTTP 联机 |
| `tests/liar_frontend_tests.py` | 本机 Chrome 实测邀请、选牌、质疑、暂离续座、窄屏与完整终局，状态和日志使用临时实例 |
| `tests/honor_tests.py` | 荣誉标识底座：颜色/符号白名单、非法令牌丢弃与拒绝、称号清洗裁剪、部分更新与 `--clear` 语义、`honor_of` 全空返回 None |
| `tests/review_storage_tests.py` | 账本损坏/权限/写入/替换失败保留数据、HTTP 错误不泄漏、运维独占及回归环境隔离 |
| `tests/review_multiplayer_tests.py` | 同账号续座、三类牌桌终局优先补回本人空位并保留绑定、画猜离场命中、麻将振听与抢杠唯一役 |
| `tests/stocks2_tests.py` | 第二炒股落盘、累计佣金/冻结/旧委托迁移、截断历史买卖单直接撤单保存与重复请求、每日龙虎榜 |

### `validate.py`（题库自检）

结构校验 → 分轴 → 自洽性（每类全选自己必须判成自己）→ 28 对两两区分度（≥2 题分开）→ 2000 次随机抽样可达性。
**出口码非 0 = 不能提交。**

### `tools/`（运维脚本，非运行必需）

| 文件 | 作用 | 什么时候用 |
|---|---|---|
| `tools/build_rapfi_compat.sh` | 在 Linux 上重建 `vendor/rapfi/compat/`（jammy 的 glibc 2.35 + libstdc++ 12 + libgcc_s 12 + ld-linux）与 `run-rapfi.sh` 包装脚本，自动自检能否 `START 15`；产物**不入 git**（`.gitignore` 已挡），换机靠脚本还原 | 服务器重建 / 换机 / 部署侧 compat 丢了（丢了 AI 静默退化成随机落子，详见 DEPLOY「五·补」）；服务器升级到 glibc≥2.34 后则应删掉这层 |
| `tools/monthly_report.py` | **月度活动报表**（只读 `plays.db` + `state.json`）：总览/按游戏/玩家榜/每日活跃/积分榜，`--csv` 导出 utf-8-sig 表格；`--exclude-bots` 剔 AI 代打与无 pid 记录 | 月底下架前做用户活动统计（OPS 第六节） |
| `tools/rapfi_ab.py` | **Rapfi 三配置循环赛标定**（引擎对引擎）：D3/D4/D5 三个时限档两两互打、先后手轮换，积分表+每手均时+结论，直接测"这台服务器上哪档配置最强"（2026-11-13 难度梯度倒挂的实锤工具）；`--per-pair/--ms3/--ms4/--ms5/--bin` 可调 | 服务器/本地标定 AI 档位强度、调时限前后对照 |
| `tools/econ_sim.py` | 农场经济模拟器：复用规则核心，比较有无农场的合成情景，可调整活跃率、外部收入和消费；结果仅在所用假设下适用 | 部署前评估与调整参数 |
| `tools/econ_report.py` | 只读汇总指定日期的全站经济账目和农场发分占比；覆盖未核实或缺少对照时不判通过 | `python tools/econ_report.py --start 2026-01-01 --end 2026-01-28` |
| `tools/stock_sim.py` | **游戏股价格算式模拟器**（2026-11-14 游戏股批前置，设计验证用非生产代码）：真实 `plays.db` 回放 + 合成战场，复现红队攻击组合（尖峰散场做空/地板狙击/七股刷手/组织者溢价）算日均超额收益；`--sweep` 参数网格找 PASS 区。结论：默认参数（λ0.02/α0.02/β0.03/v0 0.02/κ2）全网格 PASS | 改 `gq/games/stocks.py` 价格引擎或信号口径前 / 改参数后复验；正式数值仍由经济批 `econ_sim.py` 拍板 |
| `tools/stock_demo.py` | **游戏股演示数据注入**（本地看效果用，正式盘别跑）：造 72h 假游玩日志（傍晚峰+异动场次）+ 回拨行情桶，下次轮询一次性重放出 K 线/异动/浮盈亏；pid 带 `demo-` 前缀且 score=NULL 不进榜单；`--apply` 跑前自动备份 `_backup/`，`--clean` 清演示记录 | 市场刚开张全是面值 10.00 时看效果；停服务后跑 |
| `tools/pack.sh` | **本机打包**（Git Bash）：按 DEPLOY 第二节清单生成最小运行包，自动排除 docs/线上数据/日志/缓存/compat；包内清单自检（含违禁项即失败）；产物 + `.md5` 落 `_backup/deploy/`，`--encrypt` 可选 openssl 加密（临时口令只打印一次） | 每次部署前在本机跑，产出交给中转上传 |
| `tools/deploy.sh` | **服务器侧部署**（bash）：staging 解包 + 目标 python 语法预检 → 备份 `state.json`/`plays.db`（sqlite backup API）+ 代码快照 → 解包安装 → 测试服还原并校验 `gq/auth.py` → 静态文件 md5 确认 → `systemctl restart` → 健康检查（401/303/api-state 200）→ 失败打印回滚指令。**默认只动测试服（8788）；`--prod` 才动正式服且需输入 `PROD` 二次确认** | 服务器上跑：先测试服彩排，再 `--prod`；首次使用前按 DEPLOY 第五/五·附二核对目录、单元、口令 |
| `tools/cc_audit.py` | **危机合约（CC）组合平衡审计**（2026-11-18；**CC2 流式化**）：按 `cc_check` 同规则枚举合法组合（当前 150052，CC2 后）× 9 个代表流派固定场（固定 seed/手牌/小丑/牌型等级），评估单手分变化 + 资源/经济压力增益，输出每流派 Top3 / 高频组合 / 单条 debuff 边际损失（白送点数检测）/ 统治级组合 / 低风险高收益检查；`--combo 'd1,d2+b1,b2'` 单组合查询、`--json` 机器可读、`--out` 保留行落盘（流式口径：低风险全量 + 每流派 Top3）、`--seed` 稳健性对照。结论与建议调价见 ROGUE-PLAN §8.2.3 / §8.2.3b | 调整 `data/rogue_cc.json` 点数/效果前后对比；新增 debuff/buff 后重跑（CC2 口径全量约 7 分钟/seed） |
| `tools/shutdown_stats.py` | **关服统计管线**（2026-11-28）：读一份冻结快照（state.json + plays.db，只读）→ `stats.json`（全站七维统计 + 五绝/专项/趣味/集体/抽象五组奖项胜者+证据行）；幽灵座席 pid 只计总量不进个人奖；`--exclude-awards-pids` 默认剔站长席；纯标准库，本地与服务器均可跑 | 关服典礼（11-28）冻结快照后跑终榜；复盘报告数据源 |
| `tools/shutdown_poster.py` | **关服典礼物料生成器**（2026-11-28）：读 `stats.json` → `deliverables/shutdown/` 下 9 张海报 HTML（复用小币扫雷暗色模板）+ 典礼流程单；语录墙 17 条内置；冻结后重跑即刷新全部数字；HTML→PNG 走本地 http.server + 浏览器截图（file:// 不可直接截） | 典礼当晚冻结后与 shutdown_stats.py 一起跑 |

### 顶层其他

| 文件 | 作用 |
|---|---|
| `mahjong/` | Python 麻将规则库（算役/听牌，vendored 第三方的历史位形——新 Python 库一律进 `vendor/`，见 AGENTS.md）；`gq/games/mj.py` import 它 |
| `regress.py` + `regress_baseline.json` | 隔离实例行为回归：按 COPY 白名单起影子实例对基线跑（条数以 `regress_baseline.json` 实际为准）；改行为/加功能后必跑 |
| `_backup/` | 服务器存档备份 + 本地快照（不进 git），清单见 `_backup/README.md` |
| `start.cmd` | Windows 一键起服（前台跑 `python app.py`） |

---

## 三、数据地图

| 文件 | 内容 | 进 git | 改了要做什么 |
|---|---|---|---|
| `state.json` | 积分/图鉴/账号/房间（运行时） | ❌ | 部署前清 rooms |
| `data/questions.json` | 小测 18 题 | ✅ | `validate.py` + 重启 |
| `data/personalities.json` | 8 张群友特征卡 | ✅ | `validate.py` + 重启 |
| `data/stickers.json` | 151 张表情包元数据（开源版 `src` 已中性化；11 张涉第三方版权的图换纯白占位） | ✅ | 重启 |
| `data/spy_words.json` | 卧底词对 129 组 | ✅ | 无需重启（每次开局重读） |
| `data/draw_words.json` | 画猜词库 200 个 | ✅ | 无需重启 |
| `stickers/*.webp` | 网页用的 151 张图（含卡池4 106-152） | ✅ | 重启（大小写敏感，路径写死） |
| `data/gacha.json` | 卡池/概率/价格/重复返分（引擎 `gq/gacha.py`；现 5 池 base/up1-4） | ✅ | 重启 |
| `data/economy.json` | 农场配置，启动时加载 | ✅ | 修改后重启，调整数值前复跑模拟与校验 |
| `data/stocks.json` | 游戏股池子白名单 + 引擎参数（λ/α/β/κ/面值/佣金；引擎 `gq/games/stocks.py`） | ✅ | 重启；改数值前先跑 `tools/stock_sim.py` 复验 |
| `data/rogue_jokers.json` | 肉鸽牌局小丑表（**150 张** = Common 61 / Uncommon 64 / Rare 20 / Legendary 5；schema 见 `docs/ROGUE-PLAN.md` §5；J1 稀有度权重 `meta.rarityWeights` + 卡级 `weight`，J2 66 行机制/贴纸落地见 J1/J2） | ✅ | 重启 |
| `data/rogue_bosses.json` | 肉鸽牌局 Boss 词条表 **29 个 = 24 普通 + 5 终局**（B8，Balatro 全量；v4 新增 the_hydra 多阶段词条 phases；effect 词表与 `showdown/min_ante/reward` 见 `rogue_core.py`「Boss 词条」段，见 `docs/ROGUE-PLAN.md` B8；后续新增 Boss 只改本文件） | ✅ | 重启 |
| `data/rogue_tags.json` | 肉鸽牌局标签池 24 种（T2，Balatro 全量；effect 词表与 `min_ante/weight` 见 `rogue_core.py`「标签」段，见 `docs/ROGUE-PLAN.md` T2；后续新增标签只改本文件） | ✅ | 重启 |
| `data/rogue_enhancements.json` | 肉鸽牌局增强 8 / 版本 4 / 蜡封 4 定义（P7-4，effect 词表见 `rogue_core.py` 头注；已并入 main） | ✅ | 重启 |
| `data/rogue_consumables.json` | 肉鸽牌局星球 9 / 塔罗 22 / 幻灵 19（Balatro 18 + 本站静音键；S2，effect 词表 + `weight/requires` 见 `rogue_core.py`「消耗品」段，见 `docs/ROGUE-PLAN.md` S2） | ✅ | 重启 |
| `data/rogue_decks.json` | 肉鸽牌局开局牌组 16 行 = normal + Balatro 15 套（D2，含绿/魔术/星云/幽灵/废弃/棋盘/黄道/立体/等离子/混沌；字段词表见 `rogue_core.py`「牌组」段，见 `docs/ROGUE-PLAN.md` D2b；后续新增牌组只改本文件） | ✅ | 重启 |
| `data/rogue_vouchers.json` | 肉鸽牌局 Voucher 信物 32 张（V1，Balatro 16 对全表；effect 词表见 `rogue_core.py`「Voucher」段，见 `docs/ROGUE-PLAN.md` V1） | ✅ | 重启 |
| `data/rogue_stakes.json` | 肉鸽牌局赌注难度 8 档（S1，White..Gold 累积式全表；effect=stake_mods，param 词表见 `rogue_core.py`「Stake 赌注难度」段，见 `docs/ROGUE-PLAN.md` S1） | ✅ | 重启 |
| `data/rogue_packs.json` | 肉鸽牌局补充包 15 包 = 5 类 × 3 尺寸（PC，Balatro 全表；cost/size/choose/weight/family 字段词表见 `rogue_core.py`「Pack 补充包」段，见 `docs/ROGUE-PLAN.md` PC） | ✅ | 重启 |
| `data/rogue_challenges.json` | 肉鸽牌局挑战 21 行 = Balatro 20 + 本站 long_night（C1/C2；deck/stake/start/rules/goal 字段词表 + C2 新规则键见 `rogue_core.py`「Challenge 挑战牌组」段，见 `docs/ROGUE-PLAN.md` C1/C2；**RW 每行 `reward_pts` 首通积分 60/100/150**，见 `docs/ROGUE-PLAN.md` §8.2.5；**v4 每行加 `tier` 五档色标 + 空壳机制补齐（deck_ranks/pinned）**；后续新增挑战只改本文件） | ✅ | 重启 |
| `data/rogue_cc.json` | 肉鸽牌局危机合约：**debuffs 26 行 + buffs 22 行**（CC1 11+9 + CC2 14+12 + **CC3 一次性词条替换**，词条表见 `docs/ROGUE-PLAN.md` §8.2.3b/§8.2.3c；effect 词表 25 个 + 点数经济见 `rogue_core.py`「危机合约 CC」段；后续新增/调整合约只改本文件，新 effect 先补词表） | ✅ | 重启 |
| `data/rogue_items.json` | 肉鸽牌局道具系统 5 条（IT；一次性消耗品：积分商城 + 局后掉落 + 开局携带；effect 词表 + 库存上限/掉落口径见 `rogue_core.py`「道具 ITEM」段，见 `docs/ROGUE-PLAN.md` §8.2.4；后续新增/调整道具只改本文件） | ✅ | 重启 |
| `data/admins.json` | 管理员 pid 白名单（公告/汇报入口） | ✅ | 重启 |
| `vendor/*.js` | echarts.min.js 图表库 + alpine-dawn/dawn-bg 主题 | ✅ | 不改 |
| `vendor/mahjong/` | 麻将牌面 SVG（`js/mj.js` 引用） | ✅ | 不改 |
| `vendor/rapfi/` | 五子棋 AI 引擎与 NNUE 权重（服务端子进程调用，公网不可下载） | ✅ | 不改（协议坑见 [GOMOKU-AI.md](GOMOKU-AI.md)） |

字段含义见 [DATA.md](DATA.md)。

---

## 四、文档地图

| 文件 | 作用 | 什么时候改 |
|---|---|---|
| `README.md` | 门面：是什么、怎么跑、去哪找 | 换路径/启动方式/依赖时 |
| `AGENTS.md` | **规则层**：文件写入对号入座（测试进 `tests/`、备份进 `_backup/`）+ 连带同步清单，AI 开工必读 | 定/改规矩时 |
| `docs/INDEX.md` | **本文件**，总索引 | 新增文件时 |
| `docs/RULES.md` | 修改规则（硬约束） | 定新规矩时 |
| `docs/DATA.md` | 数据字段 | 改数据结构时 |
| `docs/API.md` | 系统端点清单 + 游戏路由索引（以它为准） | 加/改接口时 |
| `docs/SYSTEM.md` | 系统层↔游戏层契约（模块清单、游戏注册表协议、架构铁律） | 加新游戏 / 改 `gq/*` 系统模块时 |
| `docs/ARCHITECTURE.md` | 当前架构总览 + **多 agent 修改守则**（防撞车）+「修游戏 bug 先拆分」规则 | 改架构 / 开工前 |
| `docs/DESIGN.md` | **全站 UI / 交互设计指南**：视觉令牌、字体、颜色职责、导航、按钮、Toast、弹窗、响应式、无障碍、新功能状态与验收清单 | **所有设计和新增功能开工前必读**；改 UI/交互/文案时 |
| `docs/DEPLOY.md` | 部署清单：怎么打包（文档不上服务器）、怎么传、怎么起、怎么冒烟、备份恢复 | 换服务器/改部署方式时 |
| `docs/SERVER.md` | **机器档案**：实例规格与到期、两台实例对照（8787/8788）、`/opt` 目录布局、端口矩阵、依赖、容量增长、排障入口、换机 checklist | 换机 / 改端口目录 / 加依赖时 |
| `docs/OPS.md` | 管理手册（发积分/重置密码/备份/**维护开关与排干式发布**） | 管理流程变化时 |
| `docs/GOMOKU-AI.md` | 五子棋 AI 引擎档案：rapfi 文件清单、piskvork 协议坑、退化行为 | 改引擎 / 调协议 / 部署引擎时 |
| `docs/ROGUE-PLAN.md` | **肉鸽牌局**（Balatro 式扑克 roguelike）立项规格 + 过夜施工 checklist：冻结规格、API 契约、jokers schema、Balatro 真实数值附录、停损规则。**P0–P11 已并入 main（e2813ff）** | 施工/改规格时（改规格必须复跑 `tools/deck_sim.py`） |
| `docs/ROGUE-CC-V4.md` | **肉鸽 v4 完整策划（2026-11-18 拍板；2026-11-19 已实现推 rogue-cc）**：五档成就、挑战色标/全清条件、首通+高难重复津贴（直接发）、首通状态 UI、设置卡身份色、原版无尽曲线、多阶段 Boss、加注与非目标、实施顺序与验收 | 改 v4 范围内奖励/成就/无尽/多阶段 Boss 前必读；§15 出伤金/彩虹线等仍待拍板 |
| `docs/FARM-PLAN.md` | **偷菜农场**设计与施工清单：6 块地、成本 80 / 名义售价 100，实际利润过收益曲线；包含接口、保护本金和模拟结果。代码已接入，尚未部署；模拟未通过推荐经济门槛 | 施工/改规格与部署评估时 |
| `docs/SHUTDOWN.md` | **关服活动总纲**（2026-11-28 立项，硬时钟 12-04 09:19 实例到期）：统计七维度、奖项 4 组约 24 项（口径+预演胜者）、终榜冻结机制、12-03 典礼夜流程、站内终章纪念页（含 I-26c 纪念册）、遗产包与倒计时排期；§9 八小口待拍板 | 关服相关任何活儿动手前；拍板后按 §3 排期施工 |
| `docs/img/` | README 截图墙（5 张 webp，1280×800，本地隔离实例实拍） | 静态参考图 | 重拍可随时替换 |
| [严格审查与优化建议-2026-11-16.md](严格审查与优化建议-2026-11-16.md) | 当前代码审查：21 项原始问题及首批 23 项修复；§2.4 记录复审的旧局迁移、旧委托撤单、终局续座、满员会话 4 项补修及回归证据 | 修复对应问题后更新验证状态 |
| `docs/archive/` | 已完结的历史文档（UX 审计总表、前端拆分 PLAN 等），只读 | 查历史时 |
| `ops.py` | 管理小工具：show / grant / resetpw / top（import app 复用读写函数） | 加管理命令时 |
| `docs/ISSUES.md` | **唯一权威进度与跟踪文件**（2026-11-06 由 ROADMAP+ISSUES 合并；**2026-11-07 大扫除**：1321→不足 200 行，做完的删正文只留归档索引）九节：一拍板清单 / 二开工中（三路 agent 派单）/ 三等验证 / 四已立项未排期 / 五经济批方向 / 六明确不做 / 七归档索引（编号→文件：行）/ 八可复用的坑 / 九改这里的规矩 | 做完一件事 / 报障 / 提需求 / 改状态时 |
| `PROJECT-BRIEF.md` | 跨工具共享的项目结论层 | 得出结论级成果时（带日期） |

---

## 五、资料地图（`资料/`，不进 git，125MB）

| 路径 | 大小 | 内容 | 用来做什么 |
|---|---|---|---|
| `资料/聊天记录导出-2026-11-05/fts_group.jsonl` | 25MB | **21.1 万条全文**，2022-12-05 → 2026-11-04 | 统计/搜索原文**首选这个** |
| `资料/聊天记录导出-2026-11-05/group_<GROUP_ID>.jsonl` | 45MB | 14.7 万条带表情包元素，2024-02 → 2026-01 | 要图片/表情包元素时用 |
| `资料/聊天记录导出-2026-11-05/essence*.json` | — | 群精华 447 条 / 对齐原文 80 条 | 找"公认名场面" |
| `资料/聊天记录导出-2026-11-05/uid_map.json` | — | NT uid → QQ 号 | fts 里换算发言人 |
| `资料/聊天记录导出-2026-11-05/emoji_names.json` | — | 商城表情 md5 → 名字 510 条 | 认表情包 |
| `资料/聊天记录导出-2026-11-05/sticker_usage.json` | — | 桌面 38 张里已确名者的使用统计 | 定表情包稀有度/文案 |
| `资料/聊天记录导出-2026-11-05/analyze*_report.txt` | — | 挖掘当天的统计快照（Top30/时段/语录/梗验证） | 快速找素材，别当最新数据 |
| `资料/聊天记录导出-2026-11-05/README.md` | — | 导出方写的字段说明 + 缺口说明 | **数据细节以它为准** |
| `资料/群友表情包/` | 39MB | 38 张原始表情包 | `stickers.json` 的 `src` 来源 |
| `资料/截图-2026-11-04/` | 18MB | 13 张 QQ 截图 | 做题时的原始素材 |

> 数据来源、解密参数、已知缺口都在 `资料/聊天记录导出-2026-11-05/README.md`，本文件不复述。
