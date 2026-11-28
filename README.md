# GroupChat_Game · 群友互动站

给一个上班族 QQ 群做的网页游戏合集：群味小测 + 表情包抽卡图鉴 + 桌游（五子棋 / 斗地主 / 麻将 / 骗子酒馆）+ 对战小游戏（手速对决 / 谁是卧底 / 你画我猜 / 连连看）+ 单人小游戏（人机五子棋 / 扫雷 / 记忆三件套 / 反应测试 / 肉鸽牌局 / 积分股市 / 玩票股市 / 偷菜农场）+ 官方红包 + 积分与可选账号。上线 30 天，服务了约百人的真实社群；这是关服后的开源存档。

![首页](docs/img/cover.webp)

## 免费送的服务器不知道怎么用？来看看这个项目吧

云厂商白嫖的轻量服务器、学生机、家里吃灰的 NAS——装个面板就没了下文？这个项目就是**一台 2C2G 小机器的完整用例**：一个 `python app.py` 把它变成朋友们的游戏厅，不需要数据库、不需要 nginx、不需要 Docker、没有任何 pip install。

- **扛得住真实流量**：约百人的群玩了 30 天，单进程 `ThreadingHTTPServer` + 单文件 `state.json` 就够（装机清单与容量账见 [docs/SERVER.md](docs/SERVER.md)）
- **门禁是现成的**：口令进站 + 防爆破限流 + 错误响应伪装成 nginx 401（扫描器看不出这是个口），账号密码 PBKDF2，全部逻辑服务端裁决
- **部署是照抄的**：[docs/DEPLOY.md](docs/DEPLOY.md) 从打包、中转上传、防火墙到 systemd 守护、备份、回滚一步步写；[docs/OPS.md](docs/OPS.md) 管日常运维（不停服维护开关、查账、报表）
- **跑分很低**：纯 Python 标准库，一个 3.10+ 解释器就是全部运行时，512MB 内存也放得下

## 它长什么样

| | |
|---|---|
| ![群味小测](docs/img/quiz.webp) | ![表情包抽卡](docs/img/gacha.webp) |
| **群味小测**：18 道题测出一张「群友特征卡」，不点真名、可认领可隐藏 | **表情包抽卡**：群友梗图做卡池，五池 UP、SSR 天井、图鉴跨设备同步 |
| ![肉鸽牌局](docs/img/rogue.webp) | ![扫雷](docs/img/mines.webp) |
| **肉鸽牌局**：《Balatro》机制复刻（粉丝致敬作，见下方声明）——150 张小丑 + 危机合约 + 商店构筑 | **扫雷**：经典三档，雷图和计时都在服务端，拼全群最快通关 |

还有：线上五子棋（rapfi AI 人机四档）/ 斗地主 / 麻将（自研算役）/ 骗子酒馆 / 谁是卧底 / 你画我猜 / 手速对决 / 连连看 / 记忆三件套 / 反应测试 / 积分股市 / 玩票股市 / 偷菜农场 / 官方红包 / 留言板——首页 19 张卡按「日常 / 单人刷榜 / 联机房间」分组。

## 为什么值得抄作业

- **零第三方依赖**：服务端纯 Python 标准库；前端原生 ES Modules 零构建，改一行刷新就能看
- **加游戏像加文件**：`gq/games/*.py` 落一个 py + `register()` 即接入，`app.py` 零编辑（协议见 [docs/SYSTEM.md](docs/SYSTEM.md)）
- **内容与代码分离**：题库 / 卡池 / 贴纸 / 词库全是 JSON，加内容不改代码；四类数据支持热加载（≤1 秒生效）
- **测试是真跑了**：`validate.py` 题库自检 + `regress.py` 218 条接口回归基线 + 145 条场景测试（隔离实例起真实 HTTP 服务）
- **30 天真实运营的文档**：架构 / 数据字典 / API / 设计规范 / 部署 / 运维 / 服务器档案全在 `docs/`，包括踩过的坑

## 快速开始

Windows 直接双击 `start.cmd`（等价于 `python app.py`，会打印带口令的本机地址）。

```bash
python app.py                          # 默认 http://127.0.0.1:8787
HOST=0.0.0.0 PORT=8787 python app.py   # 局域网 / 手机同网段访问（Git Bash）
# PowerShell 写法：$env:HOST="0.0.0.0"; $env:PORT="8787"; python app.py
```

进站要口令：密钥真值只配在环境变量（`GQ_SECRET` / `GQ_ACCESS_CODE`）或 `gq/secrets_local.py`（gitignored，模板见 `gq/secrets_local.example.py`），仓库里只有占位符 `CHANGE_ME`。不配真值也能跑（所有端一起回退占位符，本地测试自洽），但 gate 等于没有门，**对外部署前必须配**。
第一次进来用 `http://<ip>:8787/?k=<ACCESS_CODE>`，服务端种 30 天 cookie 后正常访问；分享链接会自动带上 `?k=`。

隔离实例同时设置 `GQ_STATE`（状态文件）和 `GQ_PLAYLOG`（游玩日志库），服务与 `ops.py` 查询使用相同的环境变量。`python tests/scenario_tests.py` 会为 HTTP 实例分配临时状态与日志路径。

> **部署前必须配密钥真值。** 详见 [docs/DEPLOY.md](docs/DEPLOY.md)。

改完题库先跑自检，全绿再提交：

```bash
python validate.py     # 题库结构 / 分轴 / 自洽性 / 两两区分度 / 可达性
python regress.py --check   # 218 条接口回归，零漂移才算落地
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
├─ regress.py            接口回归（218 条基线，--check 全对才算落地）
├─ regress_baseline.json 回归基线（regress.py --save 生成，进 git）
├─ ops.py                管理小工具（show / grant / resetpw / top / maint / scan）
├─ gq/                   服务端模块包
│   ├─ auth.py               口令 / SECRET / HMAC 鉴权（真值走 env / secrets_local，仓库只有占位符）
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
├─ docs/                 文档（看 docs/INDEX.md 找路；img/ 为 README 截图）
├─ vendor/               第三方前端/引擎资产（不改）：alpine-dawn 主题、echarts、mahjong/ SVG 牌面、rapfi/ 五子棋 AI 引擎
├─ tests/                回归与单测（scenario_tests.py 是公共底座：隔离服务器 + 帮手，别的测试 import 它）
├─ tools/                运维脚本（build_rapfi_compat.sh / monthly_report.py / deploy.sh / pack.sh / shutdown_stats.py 等）
├─ _backup/              本地备份快照（命名带日期与原因；不进 git）
├─ state.json            运行时数据：积分/图鉴/账号/房间（**不进 git**）
├─ plays.db              游玩日志库（**不进 git**；运行中另有 -wal/-shm）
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
| 怎么部署到一台裸服务器 | [docs/DEPLOY.md](docs/DEPLOY.md) |
| 服务器是什么配置（规格/目录/端口/容量账/换机清单） | [docs/SERVER.md](docs/SERVER.md) |
| 做到哪了、下一步做什么 | [docs/ISSUES.md](docs/ISSUES.md)（第一部分=批次进度、第二部分=问题跟踪） |
| 跨工具共享的项目结论（其他 AI 开工先读） | [PROJECT-BRIEF.md](PROJECT-BRIEF.md) |

## 第三方组件

| 组件 | 用途 | 许可证 | 说明 |
|---|---|---|---|
| [rapfi](https://github.com/dhbloo/rapfi) | 五子棋 AI 引擎（预编译二进制，独立子进程调用） | **GPL-3.0** | 不链接进本项目代码，以独立进程方式被调用；见 `vendor/rapfi/README.md` |
| mahjong（Python 库） | 日麻算役（mj 游戏） | MIT | vendored，见 `mahjong/LICENSE.txt` / `mahjong/VENDORED.md` |
| mahjong SVG 牌面 | 麻将牌面贴图 | MIT | vendored，见 `vendor/mahjong/` |
| echarts | 图表渲染 | Apache-2.0 | vendored，见 `vendor/LICENSE-ascii.rest.txt` |
| alpine-dawn | 首页背景主题 | MIT | vendored，见 `vendor/alpine-dawn.js` 头注释 |

## 机制致敬与声明

- **肉鸽牌局**是对《Balatro》（开发者 LocalThunk，发行商 Playstack）玩法的**机制复刻**：盲注-出牌倍率、小丑牌构筑、商店、天井等核心玩法与之相同。但本项目为**从零实现的原创代码**，美术自制，卡牌与 Boss 文案为社群原创梗，不含原作的任何代码、素材或文本；与原作者及发行商**无任何隶属或认可关系**。依据著作权「思想/表达二分」原则，游戏规则与玩法本身不受版权保护，本项目也刻意规避了受保护的表达层。若权利方对本复刻有任何异议，欢迎提 issue 沟通。
  > EN: The roguelike mode is an unofficial, fan-made **mechanics reimplementation** of *Balatro* (by LocalThunk, published by Playstack). All code, art and card text are original; no assets or text from the original game are included. Not affiliated with or endorsed by the original authors or publisher.
- 其余玩法的机制渊源：危机合约词条框架参考《明日方舟》同名机制；记忆三件套参考 Human Benchmark 的同类测试；斗地主、麻将、谁是卧底、你画我猜、连连看为传统/聚会玩法。均为原创代码实现，与之无代码或素材层面的关联。
- `stickers/` 表情包与题库文案来自社群成员的创作与玩梗，开源仅作学习演示用途；其中 11 张涉及第三方版权的图已替换为纯白占位。

本项目自身以 [MIT](LICENSE) 授权。`stickers/` 里的表情包来自群友创作，仅供学习演示——其中 11 张涉及第三方版权的图已替换为纯白占位，请勿用于商业用途；`data/questions.json` 等题库文案为该社群的原生梗，二次部署建议换成你自己的题目。

## 项目状态

- 2026-11-05 上线，服务约百人真实社群 30 天；2026-12-04 服务器到期后封盘
- 本仓库为关服后的开源存档：历史提交中的密钥 / IP / 群号 / 成员隐私已脱敏，题库与画像文案做了虚构化或占位处理
- 二次部署想复刻「群味」：把 `data/questions.json`、`data/personalities.json`、`stickers/` 换成你社群自己的内容即可，代码零改动

## License

[MIT](LICENSE)
