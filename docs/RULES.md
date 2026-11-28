# 修改规则

> 这份是硬约束，按「改什么 → 必须做什么」写。每条都给理由，因为违反过的坑都踩过。
> 定版：2026-11-05。改这份文件本身也要在 git 里留痕。

## 0. 一句话版本

改数据 → 重启服务 + 跑 `validate.py`；改前端资源 → 登记静态白名单；动 `SECRET` → 全群积分作废；提交前 → 自测三件套；`资料/` 与 `state.json` 永不入库。

---

## 1. 启动与自测

| 场景 | 命令 |
|---|---|
| 本地开发 | `python app.py`（127.0.0.1:8787） |
| 手机/局域网联调 | `HOST=0.0.0.0 PORT=8787 python app.py` |
| 题库自检 | `python validate.py` |
| 语法检查 | `python -m py_compile app.py validate.py` |

**自测三件套**（提交前必做，顺序别换）：

1. `python -m py_compile app.py validate.py` —— 语法
2. `python validate.py` —— 题库结构 / 自洽性 / 两两区分度 / 可达性全绿
3. 浏览器点一遍改动涉及的链路（至少：首页 → 小测 → 结果卡 → 对应游戏开局）

**没跑过的别写"已验证"。** 实测通过要在 commit message 或 docs 里写清测了什么。

---

## 2. 改题库 / 数据文件 —— 热加载为主，结构大改才重启

`questions.json`、`personalities.json`、`stickers.json`、`gacha.json` 由请求入口（过 gate 之后）调用 `gq.store.refresh_master()` / `gq.gacha.refresh()` 按 mtime 热刷新，**改完 ≤1 秒生效，不用重启**；原地更新，`from gq.store import ...` 的旧引用不会失效。

**契约（违反会被拒绝、保持旧数据并打 `[hot-reload]` 日志）：**

- `questions.json`：只许**尾部追加**或改文案；删题、中间插入、重排都会被拒（小测按 `zip(QUESTIONS_DATA, answers)` 的序号对答案，错位 = 判错卡）。
- `personalities.json`：卡 id 只增不减（历史留言 `card` 关联会断）。
- `stickers.json`：贴纸 id 只增不减（图鉴 `owned` / 卡池按 id 记）。
- `gacha.json`：缺 `pools` 这类结构破坏会被拒；**删池/改池名没有契约保护**，大改仍建议重启。

> 其余 `data/*.json`：`rogue_decks.json` / 词库每次调用重读，本来就热替换；`data/stocks.json` 等引擎参数仍按原约定重启。
> **加题时正在做小测的人交卷可能 400**（`/api/quiz/done` 校验答案数 = 当前题数）——尽量低峰加题，或接受让他重测一次。

改题库后的检查清单：

- [ ] `python validate.py` 全绿（现 18 题 / 8 卡：每卡至少出现在 3 题、28 对两两区分度 ≥2 题、2000 次随机抽样每类都测得到）
- [ ] 浏览器跑一遍完整小测（热加载无需重启；被拒绝时看 `[hot-reload]` 日志，删改 id 类变更按提示重启）
- [ ] 新卡的 `id` 不能和表情包 `id` 混用 —— **两套 ID 空间**（详见 `DATA.md`）
- [ ] 题目里的"群史梗"必须能在 `资料/聊天记录导出-2026-11-05/` 里搜到原文。搜不到的不入题（元宝总结有过转述失真的先例）

---

## 3. 静态资源白名单 —— 别为方便放开

`app.py` 的 `static_allowed()` 是**白名单**，只放行：

```python
STATIC_EXACT = {"index.html"}
STATIC_DIRS  = {"vendor", "stickers", "js"}
STATIC_DATA  = {"questions.json", "personalities.json", "trivia.json"}
VENDOR_SUB_EXTS = (".svg", ".js")   # vendor/<子目录>/<文件> 只认这两个后缀
```

新增前端要用的静态文件（新图片目录、新数据文件、新脚本）→ **必须在这三处之一登记**，否则 404。

`vendor/` 子目录是**后缀白名单**（2026-11-13 收口，见 `tests/scenario_tests.py` 的 `test_static_whitelist`）：只放行 `.svg` / `.js`。原来这条对 `vendor/<子目录>/<任意文件>` 全放行，结果 `vendor/rapfi/` 下的引擎二进制、10MB 权重、`config.toml`、部署侧 `compat/` 的 libc 全能被公网反复下载（白耗流量包，实测 `/vendor/rapfi/config.toml` 返回 200）。**新加子目录类型时先想清楚是不是前端要用的资源**——引擎/模型/配置这类服务端自用的文件本来就不该走 HTTP。

**反过来，永远不要加 `..`、不要改成 `startswith(ROOT)` 前缀判断、不要把 `data/` 整个目录放行。** 历史原因：早期实现能直读 `/state.json`（全部座位 token + 全部通行证 = 可花别人积分）、`/app.py`（含 SECRET = 可伪造任意通行证）、`/data/spy_words.json`（含卧底答案）。这是 P0 级漏洞，2026-11-05 已修，别再开回去。

需要给前端看的数据 → **走 `/api/*` 接口**，在接口里剥掉敏感字段（参考 `/api/stickers` 剥 `src`）。

---

## 4. 安全红线

| 东西 | 位置 | 规矩 |
|---|---|---|
| `SECRET` | env `GQ_SECRET` / `gq/secrets_local.py` | 通行证 HMAC 密钥 + 口令 cookie 的签名源。**改它 = 全群通行证失效**（积分、图鉴、账号绑定全断）。真值只配在部署机，仓库永远只有占位符；非改不可时，同一批提交里写迁移代码，并在 `docs/ISSUES.md` 留记录（原 ROADMAP，2026-11-06 并入） |
| `ACCESS_CODE` | env `GQ_ACCESS_CODE` / `gq/secrets_local.py` | 进站口令真值，**部署前必须配置**，且不要和任何公开过的字符串相同；别把真值写回 `gq/auth.py`（那里只有三级回退：env → secrets_local → 占位符） |
| `GATE_SIG` | `gq/auth.py` | 由 `SECRET` 派生，别手写死值 |
| `state.json` | 根目录 | 含密码哈希 + 盐、座位 token、通行证。**不下发、不入库、不截图外传** |
| 密码 | `/api/auth/register`、`/login` | PBKDF2-SHA256 6 万轮 + 每用户随机盐。别降轮数、别自己造哈希 |
| 登录限流 | `AUTH_FAILS`（内存） | 同 ID 连错 8 次锁 5 分钟。别删这个守卫 |

`采信原则`：任何从请求里来的身份（座位 token、通行证、房间号）都在**服务端**校验，前端传什么只是"申请"。

---

## 5. 数据一致性与测试隔离

- **测试别动真 `state.json`。** 两种隔离方式：
  1. **`GQ_STATE` / `GQ_PLAYLOG` 环境变量**：`GQ_STATE=/tmp/test.json GQ_PLAYLOG=/tmp/test-plays.db PORT=8821 python app.py` —— 不复制文件，状态和游玩日志均指到别处。调 API 首选这个；查询该实例的日志时，`ops.py` 使用相同的 `GQ_PLAYLOG`。
  2. **复制目录**（改 `data/*.json` / 静态文件时仍用这个）：把 `app.py` + `gq/` + `data/` + `index.html` + `js/` + `stickers/` + `vendor/` + `mahjong/` 复制到临时目录，起独立 `PORT` 实例。测完整个目录删掉。
- **同一份 state 只允许一个写实例**：app.py 启动时用 OS 文件锁（`state.json.lock`）非阻塞独占，第二个实例会被拒并提示；进程退出/被杀内核自动释放，无 stale 残留。`ops.py` 写命令使用同一把独占锁并在完成后释放，服务未停时拒绝；只读命令及 `regress.py` / `validate.py` 不抢锁。
- 并发写：`save_state` 已用**线程唯一 tmp 名** + `os.replace`，`load_state` 带读取重试。别改成固定 tmp 名、别去掉重试（Windows 上并发读会和 replace 撞共享冲突，读取失败不能当成空站）。只有文件不存在才初始化；已有文件损坏或无法读取抛 `StateReadError`。临时写入/替换最终失败抛 `StateWriteError`，禁止直接覆盖原文件，异常详情只记服务端日志。
- 改 `state.json` 结构 → 用 `setdefault` 补默认值（老用户的记录不会有新字段），参考 `pass_record()`。
- 部署前清数据：`gomoku.rooms` / `draw.rooms` / `spy.rooms` / `duel.rooms` 清空，**保留** `passes` 和 `users`。

---

## 6. 前端与服务端的信任关系

> **任何服务端会改的本地状态，客户端只当缓存。**

- 座位颜色以 `/api/gomoku/state` 返回的 `you` 字段为准，本地 `localStorage` 只是缓存，发现不一致立刻纠正。（历史 bug：换先后另一端颜色过期 → 双方都动不了的死锁）
- 画猜 `stroke` 的 `seq` 以服务端返回的权威 `len` 为准；失步就全量重拉（`drwReconcile`）。`drwPostStroke` 是串行队列，别改成并发 POST（会乱序丢笔画）。
- 图鉴 / 积分 / 成就在服务端记账，前端只渲染。别在前端算分。
- 弹幕发图只能发 `owned` 里的（服务端校验）。

---

## 7. 代码约定

- **不引入第三方依赖。** 这是刻意选择：服务端 `app.py` + 标准库 + `gq/` 纯手写模块，丢到任何一台有 Python 的机器上 `python app.py` 就能跑。要加库先说服自己为什么标准库做不到。
- 前端**零构建**：`index.html` 只是壳，逻辑在 `js/` 原生 ES 模块（store/core/http/boot，逐游戏外拆中），浏览器直接加载、无打包无 npm。不引 Vite/webpack，不加 npm 依赖。
- **多 agent 并行守则与「修游戏 bug 先拆分」规则见 [ARCHITECTURE.md](ARCHITECTURE.md)**（硬约束级别的摘录：开工先 `git status` 确认干净；`js/boot.js` 是公共冲突面，改它前先看有没有并行会话在动；**修某个游戏的 bug 前该游戏若还在 boot.js 里未拆分，先把它拆成 `js/<game>.js` 再修 bug**）。
- `vendor/` 是第三方代码，**不改**（要改就在自己的代码里覆盖）。
- 文案：对群友说话不带 AI 腔，用群里的话说。（例：footer 写"口令进站"而不是"请输入访问凭证"）
- 中文文件一律 UTF-8 无 BOM。Git Bash 里用 curl 发中文 JSON 会按 GBK 编码发出导致 400 —— **测中文接口用 Python `urllib`**。
- 新增游戏/页面前先看 `docs/ISSUES.md` 第六节「明确不做」。已经定调：**范围外的新提议默认不做**（要做得先改那一节并补规格表）。

---

## 8. 提交规范

### 入库边界

| 进 git | 不进 git（`.gitignore` 已挡） |
|---|---|
| `app.py` `index.html` `validate.py` | `state.json`（线上数据 + 密码哈希） |
| `data/*.json` `stickers/*.webp` `vendor/` | `资料/`（125MB：聊天记录、原始表情包、截图） |
| `docs/` `README.md` `PROJECT-BRIEF.md` `.gitignore` | `__pycache__/` `*.log` `_tmp*/` |

判断标准：**丢了这个文件，别人 `git clone` 下来还能跑起来吗？** 能 → 入库。不能但它是运行产物 → 不入库。

### commit message

`类型: 一句话说清改了什么`

类型用：`feat` / `fix` / `docs` / `data` / `refactor` / `chore`。

改题库用 `data:`，并在正文写清"改了哪几题 / 为什么"。
修 bug 用 `fix:`，正文写"怎么复现的 + 怎么验的"。

不许出现"更新""优化""完善"这种没信息的 message。

### 分支

单人项目，直接在 `main` 上提交。要试验大改（比如换架构）就开 `try/xxx` 分支，合不上就删，别留一堆废分支。

---

## 9. 每次改完要同步的地方

| 改了什么 | 还要改 |
|---|---|
| **要新增任何文件**（先对号入座） | [AGENTS.md](../AGENTS.md)（根目录写入规则：测试进 `tests/`、备份进 `_backup/`、入口层封清单） |
| 加了接口 / 改了接口参数 | `docs/API.md` |
| 改了 `state.json` 或 `data/*.json` 字段 | `docs/DATA.md` |
| 功能进度有变化 | `docs/ISSUES.md` 第二/三节（在做与等验证）+ 第七节（做完进归档索引） |
| 踩到新坑 / 拿到结论级成果 | `PROJECT-BRIEF.md`（带日期） |
| 换了路径 / 启动方式 / 依赖 | `README.md` |
| 改了架构 / 文件职责 / 模块边界 | `docs/ARCHITECTURE.md` + `docs/INDEX.md` |

这五份是给人（和下一个 AI）看的，不更新等于没做。
