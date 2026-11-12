# GroupChat_Game · 群友互动站

给 QQ 群**「上班之后记得来聊天」(907793802)** 做的网页：群味小测 + 五子棋 + 三个小游戏（手速对决 / 谁是卧底 / 你画我猜）+ 表情包图鉴 + 积分与可选账号（登录后跨设备同步）。

- **技术栈**：纯 Python 标准库（`ThreadingHTTPServer` + `state.json` + 全局 `LOCK`），游戏逻辑模块化在 `gq/` 包（一个游戏一个 py）；前端 `index.html` 只剩壳，逻辑在 `js/` 原生 ES 模块（store / core / http / boot，**零构建**）。主题用 vendor 里的 alpine-dawn。**零第三方依赖**。
- **本机路径**：`D:\project\4python\group_quiz`（2026-11-05 从 WorkBuddy 工作区迁入）
- **状态**：已上线（腾讯云 Lighthouse，`106.52.115.47:8787`，systemd `group-quiz` 守护；架构与部署见 [docs/DEPLOY.md](docs/DEPLOY.md) 与 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)）

## 快速开始

Windows 直接双击 `start.cmd`（等价于 `python app.py`，会打印带口令的本机地址）。

```bash
python app.py                          # 默认 http://127.0.0.1:8787
HOST=0.0.0.0 PORT=8787 python app.py   # 局域网 / 手机同网段访问（Git Bash）
# PowerShell 写法：$env:HOST="0.0.0.0"; $env:PORT="8787"; python app.py
```

隔离实例同时设置 `GQ_STATE`（状态文件）和 `GQ_PLAYLOG`（游玩日志库），服务与 `ops.py` 查询使用相同的环境变量。未设置时分别使用项目根目录的 `state.json` 和 `plays.db`。`python tests/scenario_tests.py` 会为 HTTP 实例分配临时状态与日志路径，进程内场景的日志使用内存库。

进站要口令：`gq/auth.py` 里的 `ACCESS_CODE`（当前值 `gq-59782950608fc70f`，与 `start.cmd` 保持同步——**改口令两处一起改**）。
第一次进来用 `http://<ip>:8787/?k=<ACCESS_CODE>`，服务端种 30 天 cookie 后正常访问；分享链接会自动带上 `?k=`。

> **部署前必须改 `ACCESS_CODE`。** 详见 [docs/DEPLOY.md](docs/DEPLOY.md)。

改完题库先跑自检，全绿再提交：

```bash
python validate.py
```

## 目录结构

```
GroupChat_Game/
├─ app.py                服务端入口：HTTP 路由 / 状态读写 / 口令 gate / 静态白名单（游戏逻辑已迁 gq/）
├─ gq/                   服务端模块包
│   ├─ auth.py               口令 / SECRET / HMAC 鉴权
│   ├─ points.py             积分 / 成就 / 段位
│   ├─ rooms.py              多人房共享壳（房号 / 心跳 / 断线宽限）
│   ├─ registry.py           游戏注册表（新游戏落一个 py 即接入）
│   └─ games/                一个游戏一个 py（gomoku/duel/spy/draw/ddz/mj）
├─ index.html            前端壳：head + CSS + 视图容器 + module 引用（~1200 行）
├─ js/                   前端 ES 模块（零构建）
│   ├─ store.js              共享状态（S 对象）
│   ├─ core.js               $ / esc / tpl / toast
│   ├─ http.js               KINV / gjson / apiPost
│   └─ boot.js               应用主体：路由 + 各功能/游戏逻辑（游戏逐个外拆中）
├─ validate.py           题库自检：结构 / 分轴 / 自洽性 / 两两区分度 / 可达性
├─ regress.py            接口回归（164 条基线，--check 全对才算落地）
├─ ops.py                管理小工具（show / grant / resetpw / top / scan）
├─ data/                 题库与词库（进 git；改了要重启）
│   ├─ questions.json        小测 14 题
│   ├─ personalities.json    8 张「群友特征卡」
│   ├─ trivia.json           群史认证彩蛋 8 题
│   ├─ stickers.json         表情包元数据（现 48 张，含 src 原始文件名，服务端下发前剥除）
│   ├─ gacha.json            卡池配置（多池 / UP 池，加池 = 改配置零代码）
│   ├─ spy_words.json        谁是卧底词对 30 组（每次开局重读 = 可热替换）
│   └─ draw_words.json       你画我猜词库 60 个（同上）
├─ stickers/             网页实际用的 webp（48 张）
├─ vendor/               alpine-dawn 主题（第三方，别改）
├─ state.json            运行时数据：积分/图鉴/账号/房间（**不进 git**）
├─ docs/                 文档（看 docs/INDEX.md 找路）
├─ 资料/                 原始素材与聊天记录导出 125MB（**不进 git**）
└─ .gitignore
```

## 文档怎么找

| 想知道 | 去看 |
|---|---|
| **现在架构长什么样、改东西去哪个文件、多 agent 怎么改不撞车** | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| 全仓索引（代码 ↔ 数据 ↔ 资料 对照） | [docs/INDEX.md](docs/INDEX.md) |
| **改东西的规矩**（改完要做什么、哪些不能碰） | [docs/RULES.md](docs/RULES.md) |
| 数据文件每个字段是什么意思 | [docs/DATA.md](docs/DATA.md) |
| 47 个接口干什么、怎么鉴权 | [docs/API.md](docs/API.md) |
| 怎么上腾讯云 | [docs/DEPLOY.md](docs/DEPLOY.md) |
| 做到哪了、下一步做什么 | [docs/ISSUES.md](docs/ISSUES.md)（原 ROADMAP 已并入，第一部分=批次进度、第二部分=问题跟踪） |
| 跨工具共享的项目结论（其他 AI 开工先读） | [PROJECT-BRIEF.md](PROJECT-BRIEF.md) |
