# ARCHITECTURE · 当前架构与修改守则

> 给人和 AI 看的「现在长什么样、要改去哪改、怎么改不撞车」。
> 定版：2026-11-06（前端拆分步 0–4 落地后）。改架构必须同步改这份 + `INDEX.md`。
> 施工过程与坑清单在 [PLAN-frontend-split.md](archive/PLAN-frontend-split.md)（已归档）；系统层契约在 [SYSTEM.md](SYSTEM.md)。

## 一、总览

```
浏览器                                     服务器（python app.py，零第三方依赖）
┌────────────────────────────┐            ┌──────────────────────────────────┐
│ index.html（壳，无业务 JS） │  gate cookie│ app.py（入口）                    │
│   ├─ vendor/dawn-bg.js     │◄───────────►│   ├─ 路由 if 链（系统端点，43 处）  │
│   └─ js/boot.js (module)   │  /api/* JSON│   ├─ 静态白名单 static_allowed()  │
│       ├─ core.js   工具层   │            │   ├─ gq/auth.py     口令/SECRET   │
│       ├─ http.js   请求层   │            │   ├─ gq/points.py   积分/成就     │
│   ├─ gq/economy.py  积分流量聚合  │
│       ├─ store.js  状态层   │            │   ├─ gq/rooms.py    共享房壳      │
│       └─ <game>.js …游戏层  │            │   └─ gq/games/*.py  游戏（注册表） │
│ （游戏逐个从 boot 外拆中）    │            │      registry 自注册，app.py 零编辑│
└────────────────────────────┘            └──────────────────────────────────┘
```

- 服务端：`app.py` 做 HTTP 编排、门禁及白名单；游戏逻辑放在 `gq/games/*.py`，模块通过 `register()` 自注册。需要中央门禁或榜单时仍须修改对应系统端点。
- 前端：`index.html` 只剩 head/CSS/视图容器；**逻辑全部在 `js/` 原生 ES 模块**，浏览器直接加载，无构建、无 npm。
- 依赖方向（**禁止反向**）：`boot/<game>` → `store` / `core` / `http`。store/core/http 互相不依赖、不依赖 boot。

## 二、前端文件职责（js/）

| 文件 | 职责 | 谁可以改 |
|---|---|---|
| `store.js` | 共享状态 `S`：view / PASS / PTS / FEED / MESSAGES / TYPES / owned / replyStk / RATES 等全部跨模块状态 | 加共享字段时；改前确认没有并行会话在动 |
| `core.js` | `$` / `esc` / `tpl`（插值默认转义）/ `raw` / `toast` / `pad` | 基本冻结；加全站工具才动 |
| `ui.js` | 全站反馈层：Toast / Dialog / 行内错误 / 按钮 loading（DESIGN §6 §7）；`core.js` 的 toast 家族反向委托给它 | 改全站反馈行为时；游戏专属表现不要在这里加 |
| `http.js` | KINV 口令存取与自愈 / `gjson`（401 自动重进站，**2026-11-05 白屏修复热区，改动需回归删 cookie 场景**）/ `apiPost` | 请求层变化才动 |
| `boot.js` | `showView` 路由 + 小测/留言板/图鉴/红包/**未拆游戏** | **公共冲突面**——守则见第四节 |
| `draw.js` | 画猜私有会话、画布与串行笔画队列、轮询、选词和猜词；boot 只保留路由与刷新 hook | 改画猜时 |
| `num.js` | 验证码记忆的局次、展示与过场定时器、渲染及交卷 | 改验证码记忆时 |
| `liar.js` | 骗子酒馆私有会话、选牌、轮询、质疑与判罚展示，复用共享房壳前端工具 | 改骗子酒馆时 |
| `farm.js` | 农场地块、邻居、记录、榜单及带版本的请求对账 | 改农场时 |
| `solo.js` | 单人请求凭证注入、生命显示、榜单及结算展示；重开回调由各游戏传入 | 改单人共用行为时 |
| `<game>.js` | 已拆分游戏的一切逻辑（状态对象、轮询、渲染、请求） | 改该游戏时只动这个文件 |

游戏私有状态（G/SPY/DUL/DRW/DDZ/MJ/CH/NM/SQ/MN/HB/R）住在各自模块，**不进 store.js**；只有跨模块共享的才进。

## 三、改东西去哪个文件（任务→文件映射）

| 任务 | 前端 | 服务端 |
|---|---|---|
| 修某游戏 bug | 该游戏已拆 → `js/<game>.js`；未拆 → **先拆分再修**（见第五节） | `gq/games/<game>.py` |
| 改小测/留言板/图鉴/红包/首页 | `js/boot.js` 对应函数（这些还在 boot 里） | `app.py` 对应分支 |
| 加共享字段/常量 | `js/store.js` | — |
| 改请求行为/gate 自愈 | `js/http.js` | `gq/auth.py` |
| 改 Toast / 确认弹窗 / 行内错误 / 按钮 loading | `js/ui.js` + `index.html` 末尾「UI-FRAME」段的 `.ui-*` / `.btn.danger` | — |
| 改视图结构/样式 | `index.html`（CSS 全在这） | — |
| 加系统接口 | — | `app.py` if 链 |
| 加新游戏 | 新 `js/<game>.js`（一开始就独立成文件） | 新 `gq/games/<game>.py` + `register()` |

## 四、多 agent 修改守则（防撞车）

1. **开工序**：`~/AGENTS.md`（机器级）→ `PROJECT-BRIEF.md`（项目结论）→ 本文件 → `git status` **确认工作树干净**。有未提交改动 = 可能有并行会话，先问用户处置，别叠着改。
2. **游戏任务认领 = 文件所有权**：一个 agent 修一个游戏，只动 `js/<game>.js` + `gq/games/<game>.py` 这一对。两个 agent 不许同时认领同一个游戏。
3. **公共文件最小改动**：`app.py`、`js/boot.js`、`js/store.js` 是所有游戏的公共面。
   - `js/boot.js` 上允许的改动只有：加一行 import、showView 加一个分支、全局 resize/心跳里加一个接线点。**游戏逻辑留在 boot 里就是欠账，见第五节。**
   - `app.py` 上允许的改动只有：系统端点。游戏端点问题去 `gq/games/`。
   - 改公共文件前 `git log --oneline -1` + `git status` 再看一眼时间戳，确认没人正在动。
4. **验收口径**（改动落地标准）：`py_compile` + `regress.py --check` 176 条全对 + `validate.py` 全绿 + 浏览器实流（涉及前端改动时：首屏 modCount=15、零 console 异常、改动链路点一遍）。**基线全对不等于没 bug**——基线没覆盖的路径必须实流补测（历史教训见 BRIEF 2026-11-06 架构批）。
5. **提交纪律**：一个游戏/一个关注点一个 commit，message 写实测了什么；公共文件与游戏文件分开提交，回滚时游戏文件可单独回。
6. **门禁命令**（每单必跑）：`python validate.py`｜`python tests/<模块>_tests.py`｜`python tests/scenario_tests.py`｜引擎改动：`python tools/gen_vectors.py && node tools/preview_conformance.js`｜`python regress.py`（形状变化 `--save --force`，CRLF 假 diff）。
7. **隔离实例**：子进程必须传 `PORT=888x` + `GQ_STATE=.tmp/...json` + `GQ_PLAYLOG=.tmp/...db`；跑完按端口杀进程、清 `.tmp` 子目录。
8. **冲突面清单**：`index.html`、`js/boot.js`、`js/store.js`、`app.py` 路由 if 链、`regress.py` 的 `COPY_FILES/COPY_DIRS`（新增运行必需文件必须同步，否则基线是假的）。
9. **验收分工**：主 agent 验逻辑/数字/接口形状；动画观感/手感交用户。
10. **本项目高频坑**：`classList.add` 带空格 SyntaxError；`.view` 动画 transform 让 fixed 弹窗错位；uid 字符串/数字两侧 `String()` 统一；`apiPost` 仅 403 重试带 pass/sig；改前端 JS 后旧 tab 硬刷新。

> 通用编排方法论（拆单/发单/验收三层/门禁四原则/交接骨架）在 `~/AGENTS.md` 第八节；本节只记本项目落地值。

## 五、修游戏 bug 先拆分（2026-11-06 用户拍板）

> **规则：要修某个小游戏的 bug 时，若该游戏前端逻辑还在 `js/boot.js` 里未拆分，必须先把它拆成 `js/<game>.js`，再修 bug。**

理由：boot.js 是多 agent 的公共冲突面；带着 3000 行大文件修游戏 bug，diff 混、回滚难、并行必撞。拆分是纯搬运 + 补 import，风险低于在纠缠状态里修 bug。

**拆分流水线**（每个游戏 0.5–2h，详见 docs/archive/PLAN-frontend-split.md）：

1. 把该游戏代码块原样切到 `js/<game>.js`（游戏私有状态对象跟走，不动 store）
2. 补 import：`S`（store）、`$`/`esc`/`tpl`/`toastPts`（core）、`apiPost`（http）、以及共享房壳 `roomPost/roomStatus`（spy/draw/duel 用，住 `js/room.js`——第一个依赖它的游戏拆分时创建）
3. boot.js：删原代码块、加 import 行、showView 分支改调导入函数、resize/心跳接线点改调导入函数
4. 验收：该游戏完整一局/一手 + 首屏 15 卡冒烟 + `regress --check` + 零 console 异常
5. 单独 commit（`refactor: 前端拆步 5——<game> 迁出 boot.js`），可独立回滚

**拆分顺序建议**（由简到繁）：chimp → num → seq → mines → duel → spy → hb → ddz → mj → draw → gomoku。
**已完成**：步 0–4（白名单 + boot.js 模块化 + core/http/store + 回前台拉取）；画猜于 2026-11-16 迁出为 `js/draw.js`，保留邀请、resize、回前台、离场和积分刷新接线。其余进度见现有 `js/<game>.js` 与 PLAN 文档。

## 六、部署注意（这批架构改动上线时）

- **顺序不能反**：先传 `js/` + 改了白名单的 `app.py` 并**重启服务**，再让新 `index.html` 生效。全站 `Cache-Control: no-store`，顺序反了用户刷新即拿到引用 `/js/*` 的 index.html 而服务端还 404 → **整站白屏**。
- 服务器 systemd：`systemctl restart group-quiz`；部署清单见 [DEPLOY.md](DEPLOY.md)。

## 七、多 agent 并行就绪度（2026-11-06 复审定稿）

| 场景 | 就绪 | 说明 |
|---|---|---|
| 并行加游戏（后端） | ✅ | `gq/games/x.py` + `register()`，app.py 零编辑（实测过探针游戏） |
| 架构卫生拦截越界 | ✅ | 游戏 import app.py → `validate.py` exit 1 |
| 并行修 bug（已拆游戏） | ✅ | `js/<game>.js` + `gq/games/<game>.py` 文件对，互不重叠 |
| 并行修 bug（未拆游戏） | 🟡 | 按第五节先拆再修；**拆分动作本身动 boot.js，两个 agent 不许同时拆** |
| 并行加游戏（前端） | ❌ | 还要动 index.html（容器+CSS）和 boot.js（接线）→ 候选批「前端并行就绪」见 PLAN 文档 |
| 改共享层（app.py/store/core/http/index.html） | ❌ 串行 | 永远串行，改前 `git log -1` 看时间戳 |
| 并行改文档（BRIEF/ISSUES，原 ROADMAP 已并入） | 🟡 | 只许**追加式**登记；同一时刻只一个会话写 |
| 重建 regress 基线 | ❌ 串行 | **只有主会话跑 `--save`**；agent 新增接口后报告主会话，由主会话统一重建。基线是跟踪文件，两人同时 --save 必冲突 |
| 多实例本地调试 | ✅ | `GQ_STATE=<路径>` 换 state 文件（2026-11-06 落地）+ 同 state 启动锁防双写（`gq/store.py` `acquire_state_lock`，进程死锁自动释放）。ops 写命令共用独占锁、结束释放；只读命令及 regress/validate 不抢锁 |

**并行提交的物理隔离选项**：多 agent 真要同时开工大任务时，用 `git worktree`（每 agent 一个物理目录 + 独立分支，主会话统一合并）——注意 worktree 必然是**各自独立目录**，同一目录不可能双分支；有具体并行批次时再建，平时不养空分支。
