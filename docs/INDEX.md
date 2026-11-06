# 索引

> 一份总目录：**想知道某个东西在哪**，从这里查。
> 维护规则：新增文件必须在这里登记一行；行号会漂移，**按函数名搜索**比按行号点更靠得住。

## 一、按任务找路

| 我想…… | 去哪 |
|---|---|
| 跑起来看看 | `python app.py` → http://127.0.0.1:8787/?k=<OLD_ACCESS_CODE>；Windows 也可以直接双击 `start.cmd` |
| 改一道题 / 换一张卡 | `data/questions.json` / `data/personalities.json` → 跑 `validate.py` → **重启服务** |
| 加一张表情包 | `data/stickers.json` 加一条 + 放一张 webp 到 `stickers/` → **重启服务**（现 46 张） |
| 开新卡池 / 调 UP 概率 | `data/gacha.json` 的 `pools` 加一节（`cards` 可按稀有度锁池，如 up1 的 SSR=头像组）→ **重启服务** |
| 调卡池 / 抽卡概率 / 价格 / 重复返分 | `data/gacha.json`（**重启生效**），引擎 `gq/gacha.py`；加卡池 = 配置加一节，代码零改动 |
| 换头像 / 外观装扮 | 数据模型 = pass 记录 `cosmetics` 槽位（`gq/points.py` `APPEARANCE_SLOTS`），接口 `/api/pass/appearance`，入口在图鉴页点已拥有的贴纸 |
| 改进站口令 | `app.py` 的 `ACCESS_CODE` |
| 加前端新静态文件（图/字体/新 json） | `app.py` 的 `STATIC_EXACT` / `STATIC_DIRS` / `STATIC_DATA` —— 不登记就是 404 |
| 找某个接口实现 | `app.py` 里搜 `if path == "/api/xxx"`（老游戏/系统端点显式分支）；ddz/mj 及之后的新游戏走注册表分发，路由在各自 `gq/games/*.py`——见 [SYSTEM.md](SYSTEM.md) |
| 加一个新游戏 | `gq/games/` 落一个 py 文件 + 模块底部 `register()`（app.py 零编辑），多人牌桌直接领用 `gq.rooms.shared_room_shell`——协议见 [SYSTEM.md](SYSTEM.md) |
| 管理员发积分 / 重置密码 / 查数据 | `ops.py`（停服 → 跑命令 → 起服），手册见 [OPS.md](OPS.md) |
| 看谁在扫端口 / 爆破 | `python3 ops.py scan`（读根目录 `access.log`，运行中随时看），见 [OPS.md](OPS.md) |
| 查某个字段什么含义 | `docs/DATA.md` |
| 查聊天记录原文 / 统计素材 | `资料/聊天记录导出-2026-11-05/`（`fts_group.jsonl` 全文搜索） |
| 找原始表情包原图 | `资料/群友表情包/`（文件名 = `stickers.json` 的 `src`） |
| 部署上线 | `docs/DEPLOY.md` |

---

## 二、代码地图

### `app.py`（服务端，约 2230 行，单文件）

| 区域 | 位置 | 内容 |
|---|---|---|
| 常量区 | 1–170 | 路径、端口、上限、静态白名单、`SECRET`、`ACCESS_CODE`、`GATE_HTML` |
| 需要重启才生效的缓存 | 95–160 | `VALID_CARDS` `TYPES_DATA` `QUESTIONS_DATA` `STICKER_DATA` `STICKER_POOL` `STICKER_IDS` `RATES` |
| 鉴权 / 通行证 | `gate_cookie_ok` `sign` `pass_id` `pass_record` `valid_uid` `hash_pw` | 口令 cookie、HMAC 签名、PBKDF2 |
| 判卷 | `pick_rarity` `grade_quiz` | 抽卡稀有度、小测判卷（服务端权威） |
| 状态读写 | `normalize` `load_state` `save_state` | **带并发重试 + 线程唯一 tmp 名**，别改 |
| 五子棋核心 | `clean_rooms` `new_room` `win_line` `seat_takeable` `room_view` | 五连判定、座位可接盘、统一响应视图 |
| 多游戏共享 | **`gq/rooms.py`**（I-04 批次 A 上移）：`game_rooms` `all_taken_codes` `alloc_code` `clean_game_rooms` `find_player` `beat` `prune_members` `resume_player` `settle_shared_room` + 牌桌路由壳 `shared_room_shell` | 跨游戏房号去重、过期清理、心跳、断线宽限；`app.py` 只 import 使用 |
| 游戏模块 | `gq/games/*.py` | 一个游戏一个文件，模块底部 `register()` 自注册（`gq/registry.py`）；ddz/mj 已迁入，gomoku/duel/spy/draw 在 app.py 待迁（B 批） |
| 积分 / 生涯 / 成就 | `grant_daily` `st_inc` `st_min` `pass_display` `add_report` `check_ach` `gomoku_tier` `duel_tier` `spy_tier` `draw_tier` `rx_tier` | 每日额度、终身统计、22 个成就、五套段位 |
| 手速对决 | `duel_finalize` `duel_view` | 按到达时间排名、抢跑判定 |
| 谁是卧底 | `spy_alive` `spy_check_over` `spy_advance` `spy_view` | 放逐结算、平票跳过、轮转 |
| 你画我猜 | `draw_players` `draw_end_round` `draw_view` | 画师轮换、首中结算、笔画增量 |
| HTTP 层 | `class Handler` (846+) | `do_GET`(903) / `do_POST`(1037) 的 if 链 |

**改任何 `data/*.json` 之后必须重启** —— 上面那批缓存只在进程启动时读一次。例外：`spy_words.json` / `draw_words.json` 每次开局重读。

### `index.html`（前端，约 2190 行，单文件）

| 区域 | 位置 | 内容 |
|---|---|---|
| 样式 | 4–400 | 主题变量 + 各视图样式 |
| 视图容器 | 401–570 | `#view-home` `#view-quiz` `#view-reaction` `#view-gacha` `#view-profile` `#view-board` `#view-gomoku` `#view-spy` `#view-draw` `#view-duel` |
| 邀请口令 | 571–576 | `KINV`：从 `?k=` 读、存 `localStorage.gq-k`、复制分享链接时自动拼回 |
| 工具 / 路由 | `$` `esc` `showView` `showTypeDetail` | **`esc()` 是 XSS 防线，所有用户输入走它** |
| 小测 | `renderQuestion` `grade` `renderCard` `renderResult` `renderTrivia` | 14 题流程、8 张卡、群史认证彩蛋 |
| 留言板 | `loadBoard` `renderBoard` `submitReply` | |
| 图鉴 / 抽卡 | `loadOwned` `doDraw` `renderDex` `stickerHtml` | |
| 五子棋 | `gFetchState` `gApply` `gSetupCanvas` `gDraw` `gTap` `gStartPoll` + `gRender*` | **`gApply` 里颜色以服务端 `you` 为准**，别改成本地判断 |
| 手速 / 卧底 / 画猜 | `renderDuel` `renderSpy` `renderDraw` + `drw*` 系列 | `drwPostStroke` 是**串行队列**，别改并发 |
| 战绩页 | `renderProfile` | 段位 + 成就 + 生涯统计 |

### `validate.py`（题库自检）

结构校验 → 分轴 → 自洽性（每类全选自己必须判成自己）→ 28 对两两区分度（≥2 题分开）→ 2000 次随机抽样可达性。
**出口码非 0 = 不能提交。**

---

## 三、数据地图

| 文件 | 内容 | 进 git | 改了要做什么 |
|---|---|---|---|
| `state.json` | 积分/图鉴/账号/房间（运行时） | ❌ | 部署前清 rooms |
| `data/questions.json` | 小测 14 题 | ✅ | `validate.py` + 重启 |
| `data/personalities.json` | 8 张群友特征卡 | ✅ | `validate.py` + 重启 |
| `data/trivia.json` | 群史认证彩蛋 8 题 | ✅ | 重启（前端 fetch，浏览器缓存需强刷） |
| `data/stickers.json` | 38 张表情包元数据（含 `src`） | ✅ | 重启 |
| `data/spy_words.json` | 卧底词对 30 组 | ✅ | 无需重启（每次开局重读） |
| `data/draw_words.json` | 画猜词库 60 个 | ✅ | 无需重启 |
| `stickers/*.webp` | 网页用的 38 张图 | ✅ | 重启（大小写敏感，路径写死） |
| `vendor/*.js` | alpine-dawn 主题 | ✅ | 不改 |

字段含义见 [DATA.md](DATA.md)。

---

## 四、文档地图

| 文件 | 作用 | 什么时候改 |
|---|---|---|
| `README.md` | 门面：是什么、怎么跑、去哪找 | 换路径/启动方式/依赖时 |
| `docs/INDEX.md` | **本文件**，总索引 | 新增文件时 |
| `docs/RULES.md` | 修改规则（硬约束） | 定新规矩时 |
| `docs/DATA.md` | 数据字段 | 改数据结构时 |
| `docs/API.md` | 52 个接口 | 加/改接口时 |
| `docs/SYSTEM.md` | 系统层↔游戏层契约（模块清单、游戏注册表协议、架构铁律） | 加新游戏 / 改 `gq/*` 系统模块时 |
| `docs/DEPLOY.md` | 部署清单 | 换服务器/改部署方式时 |
| `docs/OPS.md` | 管理手册（发积分/重置密码/备份） | 管理流程变化时 |
| `ops.py` | 管理小工具：show / grant / resetpw / top（import app 复用读写函数） | 加管理命令时 |
| `docs/ROADMAP.md` | 进度与下一步 | 做完一件事时 |
| `docs/ISSUES.md` | **问题 / 需求唯一跟踪表**（`I-xx` 报障与新需求、`L-xx` 历史遗留，含复现与验收口径） | 报障 / 提需求 / 改状态时 |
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
