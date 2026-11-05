# GroupChat_Game · 群友互动站

给 QQ 群**「上班之后记得来聊天」(907793802)** 做的网页：群味小测 + 五子棋 + 三个小游戏（手速对决 / 谁是卧底 / 你画我猜）+ 表情包图鉴 + 积分与可选账号（登录后跨设备同步）。

- **技术栈**：纯 Python 标准库（`ThreadingHTTPServer` + `state.json` + 全局 `LOCK`），前端单文件 `index.html`（原生 JS），主题用 vendor 里的 alpine-dawn。**零第三方依赖**。
- **本机路径**：`D:\project\4python\group_quiz`（2026-11-05 从 WorkBuddy 工作区迁入）
- **状态**：功能已冻结，本地验收通过，**待部署腾讯云**

## 快速开始

Windows 直接双击 `start.cmd`（等价于 `python app.py`，会打印带口令的本机地址）。

```bash
python app.py                          # 默认 http://127.0.0.1:8787
HOST=0.0.0.0 PORT=8787 python app.py   # 局域网 / 手机同网段访问（Git Bash）
# PowerShell 写法：$env:HOST="0.0.0.0"; $env:PORT="8787"; python app.py
```

进站要口令：`app.py` 里的 `ACCESS_CODE`（当前 `shangban-2026`）。
第一次进来用 `http://<ip>:8787/?k=shangban-2026`，服务端种 30 天 cookie 后正常访问；分享链接会自动带上 `?k=`。

> **部署前必须改 `ACCESS_CODE`。** 详见 [docs/DEPLOY.md](docs/DEPLOY.md)。

改完题库先跑自检，全绿再提交：

```bash
python validate.py
```

## 目录结构

```
GroupChat_Game/
├─ app.py                服务端全部逻辑（路由 / 状态 / 五子棋 / 三个小游戏 / 积分 / 账号 / 口令 gate）
├─ index.html            前端全部（单文件：视图切换 + 各游戏渲染 + 轮询）
├─ validate.py           题库自检：结构 / 分轴 / 自洽性 / 两两区分度 / 可达性
├─ data/                 题库与词库（进 git）
│   ├─ questions.json        小测 14 题
│   ├─ personalities.json    8 张「群友特征卡」
│   ├─ trivia.json           群史认证彩蛋 8 题
│   ├─ stickers.json         38 张表情包元数据（含 src 原始文件名，服务端下发前剥除）
│   ├─ spy_words.json        谁是卧底词对 30 组（每次开局重读 = 可热替换）
│   └─ draw_words.json       你画我猜词库 60 个（同上）
├─ stickers/             网页实际用的 38 张 webp
├─ vendor/               alpine-dawn 主题（第三方，别改）
├─ state.json            运行时数据：积分/图鉴/账号/房间（**不进 git**）
├─ docs/                 文档（看 docs/INDEX.md 找路）
├─ 资料/                 原始素材与聊天记录导出 125MB（**不进 git**）
└─ .gitignore
```

## 文档怎么找

| 想知道 | 去看 |
|---|---|
| 全仓索引（代码 ↔ 数据 ↔ 资料 对照） | [docs/INDEX.md](docs/INDEX.md) |
| **改东西的规矩**（改完要做什么、哪些不能碰） | [docs/RULES.md](docs/RULES.md) |
| 数据文件每个字段是什么意思 | [docs/DATA.md](docs/DATA.md) |
| 47 个接口干什么、怎么鉴权 | [docs/API.md](docs/API.md) |
| 怎么上腾讯云 | [docs/DEPLOY.md](docs/DEPLOY.md) |
| 做到哪了、下一步做什么 | [docs/ROADMAP.md](docs/ROADMAP.md) |
| 跨工具共享的项目结论（其他 AI 开工先读） | [PROJECT-BRIEF.md](PROJECT-BRIEF.md) |
