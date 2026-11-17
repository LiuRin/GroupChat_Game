# 系统面契约（gq 系统层 ↔ 游戏层）

> I-04 批次 A 产物（2026-11-06）。目标一句话：**开发游戏不动系统文件，改系统不碰游戏文件**，多 agent 可并行。细案与验收记录：[ISSUES.md](ISSUES.md) I-04。

## 分层

```
app.py            HTTP 路由骨架 + 系统端点（auth/board/gacha/大厅…）+ 老游戏路由（B 批迁出）
gq/*.py           系统层（游戏只准 import 白名单中的系统模块；gacha 只被 app.py 用，
                  不在 validate 的游戏 import 白名单里）
gq/games/*.py     游戏层（一个游戏一个文件，import 即自注册）
```

| 系统模块 | 职责（游戏视角的 API 面） |
|---|---|
| `gq/auth.py` | 通行证：`pass_id(payload)` 取 pid、`sign`、门禁 `gate_*` |
| `gq/store.py` | 存储：`LOCK` / `load_state` / `save_state` / `normalize` / 静态数据缓存 |
| `gq/points.py` | 经济与档案：`grant_daily` `grant_solo` `pass_record` `st_inc/st_max/st_min` `check_ach` `add_report` `pass_display`；`curve_award(rec, nominal, day=None)` 默认用服务端日期，模拟器可注入业务日；**`transfer` 积分转移原语**（炸金花前置，抽水/护栏在玩法层）；**外观槽位 `APPEARANCE_SLOTS` + `set_appearance`**（I-02） |
| `gq/economy.py` | `record(data, source, day=None, **values)`：按日聚合实际发分、回收、退款与本金冻结释放；调用方在修改余额的同一次状态保存中记账，守恒转账不计铸分或回收 |
| `gq/playlog.py` | 对局流水 `log_play`（plays.db） |
| `gq/rooms.py` | 连接 + 房间：`PRESENCE` 心跳、`game_rooms`/`alloc_code`/`live_shared_room`/`clean_game_rooms`、断线宽限 `resume_player`/`settle_shared_room`、房主移交 `last_active_token`、**牌桌路由壳 `shared_room_shell`** |
| `gq/registry.py` | 注册表：`register()` + `GAMES` + `ROOM_GAMES`（房号分配 / room/leave / 大厅的名单源） |
| `gq/gacha.py` | 抽卡引擎：概率 / 价格 / 重复返分 / 池成员全在 `data/gacha.json`（改配置→重启生效）；**加卡池 = 配置加一节，代码零改动** |

## 游戏接入协议（注册表）

注册表路由接入：在 `gq/games/` 下落游戏模块，模块底部一次 `register()`，`app.py` 用 pkgutil 扫描并 import 后自动注册；如果新游戏需要中央注册门禁、榜单等系统能力，仍须修改对应系统端点。

```python
from gq.registry import register
from gq.rooms import shared_room_shell

def uno_play(h, payload): ...          # 玩法专属路由，fn(h, payload)，回包 h._json

_routes = shared_room_shell("uno", "UNO", 4, uno_room, uno_start)  # create/join/start 白给
_routes["play"] = uno_play
register("uno", routes=_routes, view=uno_view, tick=uno_tick, room_game=True, max_players=4)
```

- `register(name, routes, view=None, tick=None, room_game=False, playing_ttl=None, state_fn=None, tier_fn=None, max_players=None, bot_fill=False)`（照 `gq/registry.py` 实抄；`routes` 是位置参数、无默认值——只有 view/state_fn 的模块也得显式传 `None`；重复 register 同名会整条覆盖 `GAMES[name]` 而 `ROOM_GAMES` 只追加，改名两处都要顾）
- `routes`：`{action: fn(h, payload)}`，自动挂到 `POST /api/{name}/{action}`（app.py 末尾兜底查表分发）
- `view` + `tick` 双全时，`GET /api/{name}/state` 自动获得通用处理器：进房鉴权 → 惰性 tick（轮询即心跳，不建后台线程）→ 断线结算 → 返回 `{"state": view(...)}`
- 无房间 / 无回合的异步游戏（农场）：使用 `routes` 和 `state_fn` 自定义 GET state，`view/tick` 留空；不加入 `ROOM_GAMES`
- `state_fn(h)`：**自定义 GET state**（gomoku/duel/spy/draw 各有结算/清理逻辑，不走 view+tick 通用形态）
- `tier_fn`：段位函数随游戏声明（`tiers_view` / 榜单查表聚合），points.py 不再堆中央表
- `room_game=True`：进 `ROOM_GAMES`，房号分配、`/api/room/leave`、大厅自动覆盖
- `playing_ttl`：对局中房间回收 TTL 覆盖（默认 5 分钟，duel 特例已内建）
- `max_players`：多人房注册实际座位上限，中央注册门禁据此区分入座和满员观战；与玩法容量共用同一常量
- `bot_fill`：**麻将 AI 补位开关（2026-11-12 批次，目前只有 mj 开）**——壳层 start 允许用 AI 补空位开局（`startOpts.ai` 声明补几个；AI 局拒底注、人类全部离场即回收房间），决策层在 `gq/games/mj_ai.py`
- 骗子酒馆（2026-11-12）：`gq/games/liar.py` 复用 `shared_room_shell` 的 create/join；start 在本游戏内校验 2～4 人（共享 start 是固定人数），游戏视图新增字段为 PascalCase，系统信封沿用 `state/room/token/error`。终局复用 `grant_daily/liar`（胜者基础 +8，前 10 次获胜后收益降速）、`add_report`、`log_play` 与 `check_ach`；每日酒馆计数随 `pass_record` 跨天清零，生涯统计与成就保留
- 肉鸽牌局（2026-11-14，2026-11-15 并入 main）：`gq/games/rogue.py` 仅 routes + state_fn（单人，不进 `ROOM_GAMES`）；牌堆 seed 由 `SECRET` 派生、服务端逐手权威算分；终局 `grant_solo` + `st_max rogue_best_depth` + `check_ach` + `add_report` + `log_play`；会话 `data.rogue.sessions` TTL 3h / `MAX_SESSIONS` 淘汰最久；只读榜 `board=rogue`
- `/api/rooms` 当前实现仍有固定展示名单，新增房间游戏需同步其 `caps` 和遍历名单；本批增加 liar 的大厅登记，游戏路由仍由注册表自动分发。中央 `_join_seats` 同时覆盖 liar 终局空位补座，匿名进入观战位仍放行，占座仍需注册
- 纯单人游戏（mem/mn/hb 先例）：不用注册表也行，路由仍走 app.py 显式分支——注册表是**多人/新游戏**的接入面

## 账本与续座契约（2026-11-16 修复批）

- `load_state()` 仅在文件不存在时初始化；已有文件读取或解析失败重试后抛 `StateReadError`，不能当空账本继续写。HTTP 边界返回可读失败提示，具体异常只写服务端日志
- `save_state()` 只走线程独占临时文件 → `os.replace`；写入或替换失败抛 `StateWriteError`，保留原账本，不直写覆盖原文件
- 服务与运维写命令共用 `acquire_state_lock()` 的 OS 独占锁；服务持有到退出，`ops.py` 在读改写前取得、在 `finally` 调用 `release_state_lock()`。已有写进程时运维拒绝执行，退出码 3；`honor --live` 已停用。`LOCK` 仍负责服务进程内的读改写串行化
- `shared_room_shell` 的 join 先找原 token，再找验签后相同 pass 的原座，最后才分配新位或观战。斗地主、麻将、骗子酒馆同账号跨设备重进不重复占座，局中保留原手牌与 token，大厅沿用原换 token 与房主规则。终局且原座已离场、宽限已过时，原玩家按补座换发 token，优先占回自己的空位；仅凭旧 token 补座也保留原账号绑定
- 注册满 50 人时，中央写入门禁通过 `_token_pid` 查服务端持有的身份：共享离场取 body 的 `game`，多人房查座位，记忆三件/扫雷/打砖块查内存局，肉鸽/人机五子棋查持久局。记忆局须匹配游戏名，最终仍检查 pid 已绑定注册账号；未知、已消费和未注册 token 不豁免。单人新开局继续要求签名，不接受旧局 token 代替

## 铁律（validate.py「架构卫生」强制）

1. `gq/games/*` 只准 import：`gq.{auth,store,points,playlog,rooms,registry}` + `gq.games` 包内 + 标准库 + vendored `mahjong`。**禁止 import app.py**（循环依赖 + 越界）。
2. 共享状态写操作必须 `with LOCK: data = load_state() → 改 → save_state(data)`（单锁读改写，别绕）。
3. view 只带自己的私有数据（手牌 / 谜面 / 底牌按时点公开），防伪等级照 docs/ISSUES.md 第四节表格「防伪」列分档。
4. 新游戏前端：独立 JS 文件（`STATIC_DIRS` 登记）+ index.html 挂载一小节，别往单文件深处堆（I-04 拍板）。
5. 改系统层 = 改契约：动 `gq/*` 系统模块的签名 / 语义时，同步本文件 + 全量验收（`regress.py --check` 零漂移 + `validate.py` + py_compile；回归条数以 `regress_baseline.json` 实际为准）。

## 以后可换远程（facade 预留）

系统/游戏边界已收在 `gq/` 系统模块的方法签名上。哪天真要拆进程（跨机器 / 异构语言），把这些模块对游戏的暴露面换成 HTTP client，游戏代码零改动——这是 I-04「进程内模块 API」拍板时预留的逃生口，现在不付微服务的成本。

## 批次状态

- **批次 A（✅ 2026-11-06 完成）**：rooms/registry 收编 + ddz/mj 迁入 + 架构卫生检查。验收：regress 零漂移 + validate 全绿 + ddz/mj 实流抽查。
- **批次 B（✅ 2026-11-06 完成）**：gomoku/duel/spy/draw 内联路由迁 `gq/games/` + register()；ROOM_GAMES 名单收敛（现 = spy/draw/duel/ddz/mj + liar/lianli 随 register 追加；gomoku 刻意不在名单、房号避让由 `all_taken_codes` 单独补）。
- **批次 C（✅ 大部分落地，2026-11-06~07）**：cosmetics 外观槽位（I-02/I-12）、抽卡卡池配置化（`data/gacha.json` + `gq/gacha.py`）、段位注册制（`tier_fn`）、积分转移（`points.transfer`，拼大小前置）。**未做：ctx 回包对象替代裸 handler**（仍走 `h._json`）。
