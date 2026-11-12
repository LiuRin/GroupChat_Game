# API 一览（52 个）

全部 JSON。GET 走 query string，POST 走 JSON body。**没有 PUT/DELETE。**
服务端 `app.py` 单文件，路由是 if 链，顺序即定义顺序。

## 鉴权三层

| 层 | 机制 | 缺了会怎样 |
|---|---|---|
| ① 进站口令 | cookie `gq_gate`（`HMAC(SECRET,"gate-v1")[:32]`，30 天 HttpOnly SameSite=Lax），用 `?k=<ACCESS_CODE>` 换取 | 全站任何路径（GET/POST、页面/接口）→ 统一 nginx 风格 **401**，逐字节一致，无任何指纹（2026-11-05 改：原为拦截页/403） |
| ② 通行证 | body/query 带 `pass`（uuid hex）+ `sig`（`HMAC(SECRET, pass)[:32]`）。默认匿名，登录后由账号绑定 | 返回 403「通行证无效」 |
| ③ 房间座位 | body 带 `token`（32 位），**服务端创建并持有，不下发** | 视为观战/无座 |

口令换 cookie 后保留其余 query（`?k=xx&gomoku=1234` → 303 到 `?gomoku=1234`）。前端把 `k` 记在 `localStorage.gq-k`，复制分享链接时自动带上。**没有手动输口令的页面**——进站只能靠带 `?k=` 的链接。gate 另有防爆破限流：同 IP 10 分钟内错 30 次后 `?k=` 被整体无视，错误响应与"没带口令"逐字节一致。

---

## 骗子酒馆（2026-11-12）

复用注册表与共享房壳，系统信封沿用 `room/token/state/spectator/error`；新增玩法字段使用 PascalCase。入座沿用注册门禁，匿名可观战

| 方法 | 路径 | 参数与行为 |
|---|---|---|
| POST | `/api/liar/create` | `name/pass/sig`；返回房号、座位 token 与状态 |
| POST | `/api/liar/join` | `room/name/pass/sig/token?`；原 token 续座，局中或满员进入观战 |
| POST | `/api/liar/start` | `room/token`；仅房主，2～4 人开局，终局可再开 |
| GET | `/api/liar/state?room=1234&token=…` | 返回 `state`，轮询推进超时和 5 秒判罚展示窗口 |
| POST | `/api/liar/play` | `room/token/Revision/Cards`；当前玩家扣出 1～3 张自己的牌，重复、过时请求拒绝 |
| POST | `/api/liar/challenge` | `room/token/Revision`；出牌者以外的存活玩家均可质疑上一手（含空手者），首个有效请求翻牌并执行虚拟左轮判罚 |
| POST | `/api/room/leave` | `game:liar, room, token, mode:passive/active`；复用暂离、宽限与房主移交 |

`state`：`Code/Status/Phase/Host/Round/TableRank/Players/TurnSeat/TurnEndsAt/RevealEndsAt/Last/Reveal/WinnerSeat/MustChallenge/Revision/Log/ServerNow/You`。`Phase` 为 `playing/reveal/over`（大厅为 null），时间统一毫秒。`Status` 终局仍为 `playing`，`Phase:over` 与现有牌桌一致

`Players[]`：`Seat/Name/Avatar/Pid/Nameplate/Here/Left/Alive/Shots/CardCount`，不含 token、手牌或子弹位置。`You` 仅本人下发 `Seat/Hand/IsTurn/CanChallenge/Gain/Hardship`，观众为 null。牌号 `0～5=A`、`6～11=K`、`12～17=Q`、`18～19=Joker`

`Last` 只含 `Seat/Count`；质疑后 `Reveal` 公开 `CallerSeat/OwnerSeat/Cards/Honest/LoserSeat/Shot/Dead`。`Revision` 随开局、出牌、质疑与重发递增，动作须携带最近一次版本，避免旧回合请求作用于新牌局。出牌和质疑在共享锁内按到达顺序处理：多人质疑只接受首个有效请求，后续旧版本请求拒绝；若下一家已出牌，针对旧牌的质疑同样拒绝。`CallerSeat` 始终记录实际质疑者，全是真牌时只罚该质疑者

酒馆终局仅结算一次：胜者基础 +8 分，败方 0，复用全站收益曲线，前 10 次获胜后收益降速；`You.Gain/Hardship` 是本人本局实际到账及降速标记，新开局清零。终局写全局战报与每位玩家的游玩日志。成就沿用个人资料和佩戴接口：`liar_first` 最后一杯（首次获胜）、`liar_triple` 你先别急（同局连续三次翻牌均由本人发起，换人或新局重置，不要求成功）、`liar_detective` 这把我验了（累计识破三次谎言）、`liar_survive5` 耐活王（第五次击发后仍存活，立即解锁）

## 页面与静态

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/`、`/index.html` | 主页面（拦截页也是这里出） |
| GET | `/vendor/*`、`/stickers/*` | 静态白名单放行 |
| GET | `/data/{questions,personalities,trivia}.json` | 静态白名单放行 |

其余静态路径一律 404（`state.json`、`app.py`、`validate.py`、词库都在这条线上被封）。

---

## 通用数据

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/state` | 首页快照：留言、隐藏模块、反馈列表 |
| GET | `/api/board` | 留言板；每条留言/评论带 `name`（按 `pid` **读时渲染当前名字**，注册改名后历史条目自动更新） |
| GET | `/api/scores` | 反应力榜（上限 300 条） |
| GET | `/api/stickers` | 表情包图鉴数据，**下发前剥除 `src`** |
| GET | `/api/reports` | 全局战报环形缓冲（40 条）；历史条目里的 `无名氏·pid尾4` 用当前名字重渲染 |
| GET | `/api/leaderboard?board=gomoku\|duel\|spy\|draw\|rx\|luck` | 五段位榜（gomoku/spy 按胜场、draw 按猜中、duel/rx 按最快）+ 非欧榜（luck 需 ≥10 抽） |
| POST | `/api/message` | 发留言，文字和表情至少一项；`sticker` 可选（必须是自己图鉴里的），body 可带 `pass`+`sig` 用于署名（不带=匿名） |
| POST | `/api/comment` | 评论留言；body 可带 `pass`+`sig` 用于署名（不带=匿名） |
| POST | `/api/message/edit` | 改自己的留言（pid 属主校验，留 `edited` 标记） |
| POST | `/api/message/del` | 删自己的留言（连同其回复） |
| POST | `/api/comment/edit` | 改自己的评论（同上） |
| POST | `/api/comment/del` | 删自己的评论 |
| POST | `/api/pass/appearance` | 装扮 / 佩戴（槽位制，`gq/points.py::APPEARANCE_SLOTS`）：`slot` = `avatar`（已拥有的贴纸 id 或 null）｜`nameplate`（**已解锁的铭牌 · 稀有役成就**）｜`badge`（**已解锁的普通成就**，铭牌不能进这格）；`value` = 对应 id 或 `null` 摘下。跨槽/未解锁一律 400 带人话文案，合法性只在服务端判 |
| POST | `/api/pass/pub` | 他人公开档案：积分/图鉴/称号/段位/成就，只出展示字段 |
| POST | `/api/hide` | 隐藏首页模块（站长行为，无鉴权，靠口令 gate 挡） |

---

## 通行证 / 账号

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/pass/boot` | 每次进页面调一次：签发或校验通行证、同步积分与图鉴、发每日首访 +5（进收益递减曲线）。**R1（2026-11-08）：匿名通行证只保留只读**（首页/排行榜/观战），不能进对局、抽卡、抢红包；被拦统一 `403 {"needRegister": true}`。**首访 +5 只发注册账号**：匿名 `bonus` 恒为 0。回包 `reg` 布尔 = 该 pass 是否已绑定注册账号。**R2**：同一天重复 boot 越过阈值（`lastVisit` 已是今天）→ 应得值 ×0.3 向下取整（+5 变 +1）。`reg=true` 时回包额外带 `name`/`uid`（服务端账号身份），前端据此在本地 `authed` 丢失后仍能恢复登录态。`earn` = `{nominal, rate}` 今日名义累计与下一笔边际发放率（`rate:0` = 已过顶档，单次再按 0.3 折算），前端首页「今天已赚 N 分 · 后面打 X 折」吃它 |
| POST | `/api/pass/profile` | 个人战绩页：`st` 生涯统计 + 段位 + 成就 |
| POST | `/api/auth/register` | 注册。`link` 传已验证的旧通行证 = 积分图鉴无缝带走 |
| POST | `/api/auth/login` | 登录，返回绑定的 `pass` + `sig`（跨浏览器领回同一份数据） |

注册 ID：`^[A-Za-z0-9_]{3,16}$`，小写唯一。同 ID 连错 8 次锁 5 分钟（`AUTH_FAILS`，内存）。

---

## 小测 / 抽卡

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/quiz/done` | 提交答案，**服务端重新判卷**（`grade_quiz`），每周首次 +10，记 `quiz_card` |
| POST | `/api/gacha/draw` | 抽卡。`n=1` 花 20，`n=10` 花 180；可选 `pool` 选卡池（缺省 base）。概率/保底/重复返分**全在服务端**，池定义在 `data/gacha.json` |

抽卡概率（`RATES`）：SSR 5% / SR 18% / R 32% / N 45%。重复返分（`DUPE_REFUND`）：N2 / R5 / SR10 / SSR20。

**双击兜底**：前端 `doDraw` 已有 in-flight 锁（按钮禁用 + `DRWBUSY` 忽略重复点击），服务端再加一层——同 `pass` + 同池 + 同档位在 **1 秒**内重复 POST 只扣一次费，第二次直接回放第一份 `cards`（余额/图鉴按当前状态重算），响应带 `"dedupe": true`。窗口过后恢复为新的一次抽卡。

---

## 五子棋 `/api/gomoku/*`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `.../state?code=&token=` | 房间全貌。**返回 `you` 字段告诉客户端自己是黑是白**，颜色以此为准 |
| POST | `.../create` | 建房，返回 4 位房号（跨游戏去重） |
| POST | `.../join` | 进房；满员 = 观战位（发内存 spec token） |
| POST | `.../move` | 落子。服务端判五连 |
| POST | `.../rematch` | 再来一局，自动换先（**对局未结束禁止**） |
| POST | `.../chat` | 弹幕，50 字、每人 2 秒一条、服务端落款防冒名，可带自己抽到的 `sticker` |
| POST | `.../takeover` | 注册观众接盘可接座位（对方跑了或 60 秒没动静）；匿名返回 `403 needRegister=true`。只带观战 token 时，从内存观众记录反查注册身份 |
| POST | `.../stepdown` | 退位留观战，棋盘保留 |
| POST | `.../leave` | 离开。`mode=active`（缺省，退出按钮）= 座位立即可顶；`mode=passive`（`pagehide` beacon）= 保留座位 60 秒，期间原 token 轮询即复原 |
| POST | `.../resign` | 投降：立即判负并走 rated 结算。**只有对手在场才允许**，否则 400「对面已经不在了」 |

座位规则：主动退位/离开立即释放；被动离开（关页、断网）保留 60 秒，超时或 60 秒没动静可顶；被顶者降级为观战名牌，可再接回。房间按 `max(最后动作, 双方座位最后轮询)` 计时，双方都静默 3 小时才回收；上限 24 间。**`seatPass` 经 `specs` 透传，退位接回不断绑定。**

心跳归属：`PRESENCE` 内 `tk`/`leftT` 按 **token** 记账，`black`/`white`/`leftB`/`leftW` 只是 `room_view` 按当前座位 token 重算的派生缓存。投降/接盘/弹幕冷却都查 token，**换边、一手交换、再来一局都不需要搬心跳，也不会把上一个主人的在线状态算到新主人头上**。

---

## 手速对决 `/api/duel/*`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `.../state` | 房间状态 + 服务器 `goAt` 时刻 |
| POST | `.../create` / `.../join` | 建房 / 进房 |
| POST | `.../arm` | 准备，服务端随机 1.5–4 秒后开火 |
| POST | `.../click` | 点击。**按到达服务端的时间排名**，<50ms 判抢跑 |

名次奖励：1/2/3 名 +10/6/4，其余 +2，每天 10 轮。

---

## 谁是卧底 `/api/spy/*`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `.../state` | 房间 + 自己的词；**盲卧底：进行中不下发任何人（含自己）的 role**；describe 阶段带 `deadline`（毫秒） |
| POST | `.../create` / `.../join` | 3–8 人，1–2 个卧底（按人数） |
| POST | `.../start` | 开局（**限 lobby**） |
| POST | `.../describe` | 交描述，**全员交齐同时亮**；判重只针对**本轮当前有效提交**：同文拒收，改稿会把旧说法释放给其他人用 |
| POST | `.../vote` | 隐藏投票，放逐亮身份，平票跳过 |
| POST | `.../skip` | 房主跳过卡住的人；**只对尚未投票者生效**，已提交的有效票不会被改成弃权 |
| POST | `.../again` | 再来一局（**限 over**）；清座按 `left` 判，**60 秒宽限内的被动离开者也不算人**（不再让幽灵座位凑开局人数） |

奖励：胜方 +8 / 卧底胜 +12 / 败方 +2，每天 5 局。词对每次开局重读 `data/spy_words.json`。
**结算只计在场者**（`left` 为假，含已出局者）；主动离开或宽限内被动离开的人**完全不发分**：不记 `sp_n`/`sp_w`、不进 `_gains`、不上战报，界面 `myGain=0`。

**倒计时**：describe 90s / vote 60s，由 state 轮询惰性执行（`spy_tick`）——describe 超时未交的记「未提交」进日志直接开投；vote 超时未投按弃权；在场人数 <3 立即解散（`winner=None`，`endReason="short"`，不计积分）。**连续两轮平票**同样作废，但 `endReason="tie"`，前端显示平票专属文案。

**迎新礼包**：注册送 180 分**每个 IP 每天只发一次**（`state.welcomeIP` 记录，隔天过期），堵「注册→退→匿名玩→再注册」的刷分循环。

**收益递减曲线 + R2 软衰减（2026-11-06 曲线批，2026-11-08 拍板改软衰减）**：所有**重复性铸分口**统一过 `gq/points.py::grant_repeat`——`grant_daily`（五子棋/反应/手速/卧底/画猜/斗地主/麻将）、`grant_solo`（翻牌/验证码/顺序/扫雷，**原「单人共享每天 100 分」硬池已取消**）、每日首访 +5、每周小测 +10、官方红包。按当日名义累计分五档：0–150 全额、150–300 八成、300–500 六成、500–750 四折、750 之上每次固定 +1。**R2：各渠道原有每日额度只作阈值，越过阈值后最终发放值 ×0.3 向下取整、最低 0、不兜底**（系数唯一实现点 `soft_amount`）。因此名义 1 分的渠道（扫雷踩雷、投降参与分）越阈后自然为 0；500–750 档的小额名义在阈值内仍由 `curve_award` 的 max(1,...) 保底，阈值外按 0.3 折算。各接口 `gain` / `ptsGain` / `bonus` 一律是**衰减后的实际到账**。`hardship: true` 只表示「本局已越过阈值、收益已降速」，前端文案为「今日收益已降速」；**原 `HARDSHIP_PTS=1` 辛苦分机制已废止**。**不进曲线也不乘 R2 系数**：抽卡重复卡返分（消费返还）、迎新 180（一次性）、牌桌下注转移（玩家间搬运非铸造）。

---

## 你画我猜 `/api/draw/*`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `.../state` | 房间 + 笔画**增量**（`since` 之后）+ 权威 `strokesLen`；同一 `seq` 被原地覆盖后，`since` 已越过它的观众会收到该 `seq` 的**终态补笔**（`_touchSeen`/`_touchLog` 随本次轮询一起落盘，按轮询游标裁剪） |
| POST | `.../create` / `.../join` | 建房 / 进房 |
| POST | `.../start` | 开局，画师轮换，90 秒 |
| POST | `.../stroke` | 推笔画，**响应带权威 `len`**（客户端失步就全量重拉） |
| POST | `.../guess` | 猜词，空格/大小写不敏感，首中即结算；**已离场（`left`）者一律 403**，与卧底 describe/vote 口径一致 |
| POST | `.../next` | 下一轮 |

奖励：猜者 +8 / 画者 +6，每天 15 轮。坐标 0–1000 归一化，服务端不存像素。词库 `data/draw_words.json` 每次开局重读。

---

## 红包 `/api/hb/*`

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/hb/status` | 红包情报：`active` 当前包 / `online` 在线人数 / `poolLeft` 今日剩余池。在线 ≥3 才会随机开包 |
| POST | `/api/hb/grab` | 抢红包 `{pass, sig}`。单包总额 = 发包时刻在线人数 × 8~12 分（上限 120），拆 3-5 份拼手气。**R1：必须注册**，匿名统一返回 `403 {"error": "注册后才能开始，注册后会自动回到这里", "needRegister": true}`；无活动包返回 410。每人每局限一次。**R2**：当日池剩余 `< PACKET_MIN` 时视为越过阈值——本包总额按名义值全额开、不扣池，每份 `int(nominal×0.3)`（可能为 0），回包带 `nominal` / `decayed` |

## 跨游戏

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/room/leave` | 退出房间，返回 `{ok,removed,left}`。`mode=active`（缺省，退出按钮/去观战）立即生效：大厅/结算房直接删人（`removed:true`）；卧底/画猜对局中只标 `left`（防止 num/painterIdx 位移）；手速对局中直接删人；房主立即转给最后活跃的非 left 玩家。`mode=passive`（`pagehide` beacon/断网）：标 `left` 并落盘 `left_at`/`grace_until`/`was_host`，60 秒内原 token 回来即撤销 `left`、归还房主；超时才坐实上面的转移与删人。 |

`gomoku` / `draw` / `spy` / `duel` 四个房间共用 `alloc_code`（跨游戏房号去重）、`clean_game_rooms`（过期清理）、`PRESENCE`（在线心跳）。被动离开的 60 秒宽限（`PASSIVE_GRACE`）由 state 轮询结算：到期才转移房主/删人。TTL：五子棋 3 小时；大厅/结算 10 分钟；卧底/画猜对局 5 分钟；手速对局 2 分钟；均从“最后动作或最后心跳”起算，观战轮询不计。
所有状态型响应统一走 `room_view()`：public 视图 + 心跳 + 观战名册 + 可接盘标记 + 弹幕。
