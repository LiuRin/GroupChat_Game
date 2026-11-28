# GroupChat_Game · 群友互动站

给一个上班族 QQ 群做的互动网页：群味小测 + 抽卡图鉴 + 桌游（五子棋 / 斗地主 / 麻将 / 骗子酒馆）+ 对战小游戏（手速对决 / 谁是卧底 / 你画我猜 / 连连看）+ 单人小游戏（人机五子棋 / 扫雷 / 记忆三件套 / 反应测试 / 肉鸽牌局 / 模拟炒股）+ 官方红包 + 积分与可选账号（登录后跨设备同步）。

- **技术栈**：纯 Python 标准库（`ThreadingHTTPServer` + `state.json` + 全局 `LOCK`），游戏逻辑模块化在 `gq/` 包（游戏路由 `gq/games/*.py` 自注册，见 `gq/registry.py`）；前端 `index.html` 只剩壳，逻辑在 `js/` 原生 ES 模块（**零构建**）。Python 侧**零第三方依赖**；`vendor/` 里是第三方前端/引擎资产（alpine-dawn 主题、echarts、麻将 SVG 牌面、rapfi 五子棋 AI 引擎），清单与许可证见文末「第三方组件」。
- **历史**：2026-11-05 上线，服务一个约百人的真实 QQ 群 30 天，2026-12-04 服务器到期后封盘；本仓库为关服后的开源存档，题库/贴纸/画像文案已做脱敏或虚构化处理。
- **状态**：已关服存档。架构与部署文档见 [docs/DEPLOY.md](docs/DEPLOY.md) 与 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)（部署细节已模板化，复用需自行填真实值）。

## 快速开始

Windows 直接双击 `start.cmd`（等价于 `python app.py`，会打印带口令的本机地址）。

```bash
python app.py                          # 默认 http://127.0.0.1:8787
HOST=0.0.0.0 PORT=8787 python app.py   # 局域网 / 手机同网段访问（Git Bash）
# PowerShell 写法：$env:HOST="0.0.0.0"; $env:PORT="8787"; python app.py
```

隔离实例同时设置 `GQ_STATE`（状态文件）和 `GQ_PLAYLOG`（游玩日志库），服务与 `ops.py` 查询使用相同的环境变量。未设置时分别使用项目根目录的 `state.json` 和 `plays.db`。`python tests/scenario_tests.py` 会为 HTTP 实例分配临时状态与日志路径，进程内场景的日志使用内存库。

进站要口令：密钥真值只配在环境变量（`GQ_SECRET` / `GQ_ACCESS_CODE`）或 `gq/secrets_local.py`（gitignored，模板见 `gq/secrets_local.example.py`），仓库里只有占位符 `CHANGE_ME`。不配真值也能跑（所有端一起回退占位符，本地测试自洽），但 gate 等于没有门，**对外部署前必须配**。
第一次进来用 `http://<ip>:8787/?k=<ACCESS_CODE>`，服务端种 30 天 cookie 后正常访问；分享链接会自动带上 `?k=`。

> **部署前必须配密钥真值。** 详见 [docs/DEPLOY.md](docs/DEPLOY.md)。

改完题库先跑自检，全绿再提交：

```bash
python validate.py
```

## 目录结构

```
GroupChat_Game/
├─ app.py                服务端入口：系统级路由 / 口令 gate / 静态白名单；游戏路由已迁 gq/，只剩注册表兜底分发
├─ AGENTS.md             跨工具开工规则（什么文件写到哪、写完连哪些账）
├─ LICENSE               MIT
├─ PROJECT-BRIEF.md      结论层：跨工具共享的项目结论（敏感值已脱敏为占位符）
├─ index.html            前端壳：head + CSS + 视图容器 + module 引用
├─ start.cmd             Windows 一键启动（打印带口令的本机地址）
├─ validate.py           题库自检：结构 / 分轴 / 自洽性 / 两两区分度 / 可达性
├─ regress.py            接口回归（176 条基线，--check 全对才算落地）
├─ regress_baseline.json 回归基线（regress.py --save 生成，进 git）
├─ ops.py                管理小工具（show / grant / resetpw / top / maint / scan）
├─ gq/                   服务端模块包
│   ├─ auth.py               口令 / SECRET / HMAC 鉴权
│   ├─ store.py              state.json 读写 / 文件锁 / 数据缓存
│   ├─ points.py             积分 / 收益递减曲线 / 成就 / 段位
│   ├─ gacha.py              抽卡引擎（池配置驱动）
│   ├─ playlog.py            游玩日志（plays.db，WAL）
│   ├─ rooms.py              多人房共享壳（房号 / 心跳 / 断线宽限 / 牌桌壳）
│   ├─ registry.py           游戏注册表（新游戏落一个 py 即接入）
│   └─ games/                15 个 py：注册表游戏 10（gomoku spy draw duel ddz mj lianli liar gomokuai stocks）
│                            + 显式分支游戏 3（memory 记忆三件 / mines 扫雷 / hongbao 红包）
│                            + AI 帮手 2（gomoku_ai rapfi 引擎封装 / mj_ai 断线代打）
├─ js/                   前端 ES 模块 20 个（零构建）：store/core/http/ui/boot 公共底座
│                        + 逐游戏/逐功能外拆（gomoku ddz mj spy liar lianli stocks mines gomokuai num room solo cover notice achfx …）
├─ mahjong/              vendored 日麻算役 Python 库（mj 的役种/符翻/点数；历史位形，新库一律进 vendor/）
├─ data/                 题库与词库（进 git；改了要重启，卧底/画猜词库可热替换）
│   ├─ questions.json        小测 18 题
│   ├─ personalities.json    8 张「群友特征卡」（开源版为虚构示例文案）
│   ├─ stickers.json         表情包元数据 151 张（src 已中性化为 <id>.<fmt>；其中 11 张
│   │                         涉第三方版权的图以纯白占位，见各条 scene 说明）
│   ├─ gacha.json            卡池配置（多池 / UP 池，加池 = 改配置零代码）
│   ├─ spy_words.json        谁是卧底词对 129 组（每次开局重读 = 可热替换）
│   ├─ draw_words.json       你画我猜词库 200 个（同上）
│   └─ admins.json           官方公告发送者 pid 白名单（不在静态白名单，不下发）
├─ stickers/             网页实际用的 webp（151 张，40 号已下架）
├─ vendor/               第三方前端/引擎资产（不改）：alpine-dawn 主题（alpine-dawn.js / dawn-bg.js）、
│                        echarts.min.js、mahjong/ SVG 牌面、rapfi/ 五子棋 AI 引擎
│                        （linux 二进制要 glibc 2.34，见 docs/DEPLOY.md 五·补）
├─ tests/                回归与单测（scenario_tests.py 是公共底座：隔离服务器 + 帮手，别的测试 import 它）
├─ tools/                运维脚本（build_rapfi_compat.sh：重建 rapfi 兼容运行时；
│                        monthly_report.py：月度活动报表，下架前统计用）
├─ docs/                 文档（看 docs/INDEX.md 找路）
├─ _backup/              本地备份快照（命名带日期与原因；不进 git）
├─ state.json            运行时数据：积分/图鉴/账号/房间（**不进 git**）
├─ plays.db              游玩日志库（**不进 git**；运行中另有 -wal/-shm）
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
| 接口干什么、怎么鉴权（系统级端点全列 + 注册表游戏索引，不维护端点总数） | [docs/API.md](docs/API.md) |
| 管理员的日常操作 | [docs/OPS.md](docs/OPS.md) |
| 怎么上腾讯云 | [docs/DEPLOY.md](docs/DEPLOY.md) |
| 服务器现在是什么配置（规格/目录/端口/两套实例差在哪/换机清单） | [docs/SERVER.md](docs/SERVER.md) |
| 做到哪了、下一步做什么 | [docs/ISSUES.md](docs/ISSUES.md)（原 ROADMAP 已并入，第一部分=批次进度、第二部分=问题跟踪） |
| 跨工具共享的项目结论（其他 AI 开工先读） | [PROJECT-BRIEF.md](PROJECT-BRIEF.md) |

## 第三方组件

| 组件 | 用途 | 许可证 | 说明 |
|---|---|---|---|
| [rapfi](https://github.com/dhbloo/rapfi) | 五子棋 AI 引擎（预编译二进制，独立子进程调用） | **GPL-3.0** | 不链接进本项目代码，以独立进程方式被调用；见 `vendor/rapfi/README.md` |
| mahjong（Python 库） | 日麻算役（mj 游戏） | MIT | vendored，见 `mahjong/LICENSE.txt` / `mahjong/VENDORED.md` |
| mahjong SVG 牌面 | 麻将牌面贴图 | MIT | vendored，见 `vendor/mahjong/` |
| echarts | 图表渲染 | Apache-2.0 | vendored，见 `vendor/LICENSE-ascii.rest.txt` |
| alpine-dawn | 首页背景主题 | MIT | vendored，见 `vendor/alpine-dawn.js` 头注释 |

本项目自身以 [MIT](LICENSE) 授权；`stickers/` 里的表情包来自群友创作，仅供学习演示——**其中 11 张涉及第三方版权的图已替换为纯白占位**，请勿将原版用于商业用途。

## License

[MIT](LICENSE)
