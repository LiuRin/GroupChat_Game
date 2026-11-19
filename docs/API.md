# API 地图（系统级端点 + 注册表游戏索引）

> 口径：本文只列**系统级端点**（app.py 显式 if 分支，GET/POST 两链全列）和**注册表游戏索引**（按游戏一行，不逐端点罗列）。
> 游戏路由住在 `gq/games/*.py`，模块底部 `register()` 自注册、app.py 查表兜底分发（`gq/registry.py`），新游戏落一个 py 即接入——
> 所以**不写端点总数**（"52 个"这类数字必然腐烂），游戏端点以各模块 docstring / `_routes` 定义为准。

全部 JSON。GET 走 query string，POST 走 JSON body。**没有 PUT/DELETE。**app.py 路由是 if 链，顺序即定义顺序；`/api/` 未被系统分支吃掉的落到注册表兜底分发（见文末）。

## 鉴权三层

| 层 | 机制 | 缺了会怎样 |
|---|---|---|
| ① 进站口令 | cookie `gq_gate`（`HMAC(SECRET,"gate-v1")[:32]`，30 天 HttpOnly SameSite=Lax），用 `?k=<ACCESS_CODE>` 换取 | 全站任何路径（GET/POST、页面/接口）→ 统一 nginx 风格 **401**，逐字节一致，无任何指纹（2026-11-05 改：原为拦截页/403） |
| ② 通行证 | body/query 带 `pass`（uuid hex）+ `sig`（`HMAC(SECRET, pass)[:32]`）。默认匿名，登录后由账号绑定 | 返回 403「通行证无效」 |
| ③ 房间座位 | body 带 `token`（32 位），**服务端创建并持有，不下发** | 视为观战/无座 |

口令换 cookie 后保留其余 query（`?k=xx&gomoku=1234` → 303 到 `?gomoku=1234`）。前端把 `k` 记在 `localStorage.gq-k`，复制分享链接时自动带上。**没有手动输口令的页面**——进站只能靠带 `?k=` 的链接。gate 另有防爆破限流：同 IP 10 分钟内错 30 次后 `?k=` 被整体无视，错误响应与"没带口令"逐字节一致。

---

## 页面与静态

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/`、`/index.html` | 主页面 |
| GET | `/js/*`、`/stickers/*` | 静态白名单整目录放行（`STATIC_DIRS`） |
| GET | `/vendor/*` | 子目录只放行 `.svg` / `.js`（2026-11-13 收口：rapfi 引擎二进制、权重、config 不对外） |
| GET | `/data/{questions,personalities,trivia}.json` | 静态白名单放行 |

其余静态路径一律 404（`state.json`、`app.py`、词库都在这条线上被封）。

## 通用数据

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/gate/code` | 进站自愈：过了 gate 的人可读回口令，前端拿它补 `localStorage.gq-k`——本地缓存被清也不用作废群里的分享链接 |
| GET | `/api/state` | 首页快照：留言 feed、隐藏模块、红包公开态、公告/bug 汇报（`notices`）、`amIAdmin`；轮询捎带红包在线心跳 |
| GET | `/api/rooms` | 活跃房间大厅：gomoku/spy/draw/duel/ddz/mj/liar 七类房 + 红包在线行；只列还有人的房（lianli 房不在枚举循环里——注册表 room_game=True 但大厅列表没带它，要上大厅改 app.py） |
| GET | `/api/board` | 留言板；每条留言/评论带 `name`（按 `pid` **读时渲染当前名字**，注册改名后历史条目自动更新） |
| GET | `/api/scores` | 反应力榜（上限 300 条） |
| GET | `/api/stickers` | 表情包图鉴数据，**下发前剥除 `src`** |
| GET | `/api/leaderboard` | `board=gomoku|duel|spy|draw|ddz|mj|rx|chimp|num|seq|mines|rogue|rogue_hand|rogue_cc|rogue_stake|rogue_chal|pts|luck`；另带 `span`（duel/rx 本周副榜）、`diff`（mines 三难度独立榜）、`side`（luck 欧/非酋方向）。段位榜 gomoku/spy 按胜场、draw 按猜中、duel/rx 按最快、rogue 按最深抵达层数、rogue_hand 按单次出牌最高伤害（行内 `hl` 带构筑快照：牌组/小丑/出牌/流水 + 赌注/挑战/合约/道具/纯净标记）、rogue_cc 按最高合约风险（同分比深度）、rogue_stake 按最高通关赌注（同档比深度）、rogue_chal 按完成挑战数；luck 需 ≥10 抽 |
| GET | `/api/reports` | 全局战报环形缓冲（40 条）；历史条目里的 `无名氏·pid尾4` 用当前名字重渲染。每条带 `pid` / `nm`（**当前**显示名，给前端在文本里定位名字用）/ `h`（荣誉标识，见下节）/ `pin` `days`（铭牌置顶播报，最多 3 条）。战报文本仍是纯文本快照，**服务端不产 HTML**：前端只把文本里第一处出现的 `nm` 换成带荣誉装饰的名字，名字对不上（改名后的旧战报）就保持纯文本 |
| GET | `/api/{game}/state` | 注册表游戏状态入口（见文末索引；先过 maint 门） |
| POST | `/api/message` | 发留言，文字和表情至少一项；`sticker` 可选（必须是自己图鉴里的），body 可带 `pass`+`sig` 用于署名（不带=匿名） |
| POST | `/api/message/like` | 留言点赞：一人一赞、再点=取消（pid 列表记账）；匿名没有身份，403 |
| POST | `/api/comment` | 评论留言；body 可带 `pass`+`sig` 用于署名（不带=匿名） |
| POST | `/api/message/edit`、`/api/comment/edit` | 改自己的留言/评论（pid 属主校验，留 `edited` 标记） |
| POST | `/api/message/del`、`/api/comment/del` | 删自己的留言（连同其回复）/评论 |
| POST | `/api/pass/appearance` | 装扮 / 佩戴（槽位制，`gq/points.py::APPEARANCE_SLOTS`）：`slot` = `avatar`（已拥有的贴纸 id 或 null）｜`nameplate`（**已解锁的铭牌 · 稀有役成就**）｜`badge`（**已解锁的普通成就**，铭牌不能进这格）；`value` = 对应 id 或 `null` 摘下。跨槽/未解锁一律 400 带人话文案，合法性只在服务端判 |
| POST | `/api/pass/pub` | 他人公开档案：积分/图鉴/称号/段位/成就，只出展示字段 |
| POST | `/api/hide` | 隐藏首页模块（站长行为，无鉴权，靠口令 gate 挡） |

---

## 通行证 / 账号

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/pass/boot` | 每次进页面调一次：签发或校验通行证、同步积分与图鉴、发每日首访 +5（进收益递减曲线）。**R1（2026-11-08）：匿名通行证只保留只读**（首页/排行榜/观战），不能进对局、抽卡、抢红包；被拦统一 `403 {"needRegister": true}`。**首访 +5 只发注册账号**：匿名 `bonus` 恒为 0。回包 `reg` 布尔 = 该 pass 是否已绑定注册账号。**R2**：同一天重复 boot 越过阈值（`lastVisit` 已是今天）→ 应得值 ×0.3 向下取整（+5 变 +1）。`reg=true` 时回包额外带 `name`/`uid`（服务端账号身份），前端据此在本地 `authed` 丢失后仍能恢复登录态。`earn` = `{nominal, rate}` 今日名义累计与下一笔边际发放率（`rate:0` = 已过顶档，单次再按 0.3 折算），前端首页「今天已赚 N 分 · 后面打 X 折」吃它 |
| POST | `/api/pass/profile` | 个人战绩页：`st` 生涯统计 + 段位 + 成就。`ach[]` 每行 `{id,name,desc,unlocked,tier}`；`tier` = `bronze/silver/gold/rainbow`（2026-11-17 铭牌四档，普通成就为空串），前端据此给铭牌揭幕/档案格上色 |
| POST | `/api/auth/register` | 注册。`link` 传已验证的旧通行证 = 积分图鉴无缝带走 |
| POST | `/api/auth/login` | 登录，返回绑定的 `pass` + `sig`（跨浏览器领回同一份数据） |
| POST | `/api/auth/profile` | 改用户名（登录后自助，2026-11-14 拍板）：body `pass`+`sig`+`name`。空名/超 16 字/带换行制表符一律 400（**不静默截断**）；未绑定账号 403 `needRegister`。回包 `{name}`。会同时写 `users[].name` 与 `passes[pass].name`（`pass_display` 先读档案名），所以历史留言/战报署名立刻跟着变。ID 是登录键，**不开放修改** |
| POST | `/api/auth/password` | 改密码：body `pass`+`sig`+`old`+`new`。新密码 6–64 位；`old` 错 403「当前密码不对」并计入 `AUTH_FAILS`（与登录共用一套限流：同 pass 连错 8 次锁 5 分钟——否则这里就是绕过登录限流的爆破口）。成功只换 `salt`+`hash`，`pass` 不变，别的设备登录态不掉。回包 `{ok: true}` |

前端只在 boot HTTP 成功后更新身份；500 等失败保留原 `pass/sig`，由心跳重试。退出登录清除本机账号凭证、房间/单人续局凭证与个人缓存，再以匿名身份载入；账号积分和图鉴保留在服务端。

注册名额满 50 后，中央门禁按服务端保存的座位或单人局 token 识别注册身份：`/api/room/leave` 依据 body 的 `game/room/token` 查座位；记忆三件、扫雷、打砖块查内存会话；肉鸽、人机五子棋查持久会话。记忆三件的 token 还须匹配游戏名。伪造、已消费或未绑定注册账号的 token 不放行；单人开局仍须 `pass/sig`，不能用旧局 token 代替。

注册 ID：`^[A-Za-z0-9_]{3,16}$`，小写唯一。同 ID 连错 8 次锁 5 分钟（`AUTH_FAILS`，内存）。

### 荣誉标识字段（`honor` / `h` / `hons`，2026-11-15）

**只读下发，没有任何写接口**——荣誉只能后台改（`ops.py honor`，见 `docs/OPS.md`），用户侧 `/api/pass/appearance` 不认这个字段。

- 形状：`{"c":"violet","pre":"✦","post":"♛","t":"内测老兵"}`，四项**独立可缺**；`honor_of` 只回显白名单内的值，非法令牌直接丢弃，四项全空时**不下发**（`null` / 缺键 / 空数组）。**2026-11-17 起佩戴铭牌也会派生形状**：`cosmetics.nameplate` 命中 `ACH_TIERS` 时，缺省颜色=档位（`bronze/silver/gold/rainbow`）、缺省前缀=✨；后台 honor 显式给的 `c`/`pre` 覆盖铭牌默认值。**纯铭牌派生额外带 `"src":"nameplate"`**，前端据此不弹「站主授予」荣誉揭幕（不是后台荣誉）。
- 承载位置：`/api/pass/boot`（自己的 `honor`）、`/api/pass/profile` 与 `/api/pass/pub`（档案 `honor`）、`/api/leaderboard` 每行 `h`、`/api/reports` 每条 `h`、`/api/rooms` 每房 `hons` 数组、留言/评论行 `h`、各注册表游戏视图里玩家 dict 的 `h`（五子棋为 `blackH` / `whiteH`）。
- 前端只走 `js/room.js:nameHtml(name, h)` / `seatNameHtml(p)`；字段含义与白名单详见 `docs/DATA.md` 的 `honor` 一节。

---

## 小测 / 抽卡

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/quiz/done` | 提交答案，**服务端重新判卷**（`grade_quiz`），每周首次 +10，记 `quiz_card` |
| POST | `/api/gacha/draw` | 抽卡。`n=1` 花 20，`n=10` 花 180；可选 `pool` 选卡池（缺省 base）。概率/保底/重复返分**全在服务端**，池定义在 `data/gacha.json` |
| GET | `/api/gacha/pools` | 池列表 + UP 池预览（配置驱动：加池即出现，前端零改动）。每池 `{name,label,ssr,rates,locks}`：`ssr` 是锁定的 SSR 成员（预览卡面用），`locks` 是**该池显式锁定的稀有度→张数**（2026-11-16 加）——没锁的稀有度按 `pick_card` 口径回落全图鉴，前端用它算「本池 N 张」，避免 UP 池文案与「SSR 必出本弹 N 张」自相矛盾 |

抽卡概率（`RATES`）：SSR 5% / SR 18% / R 32% / N 45%。重复返分（`DUPE_REFUND`）：N2 / R5 / SR10 / SSR20。

**双击兜底**：前端 `doDraw` 已有 in-flight 锁（按钮禁用 + `DRWBUSY` 忽略重复点击），服务端再加一层——同 `pass` + 同池 + 同档位在 **1 秒**内重复 POST 只扣一次费，第二次直接回放第一份 `cards`（余额/图鉴按当前状态重算），响应带 `"dedupe": true`。窗口过后恢复为新的一次抽卡。

---

## 单人小游戏（app.py 显式分支，不经注册表）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/reaction/start` → `/api/reaction` | 反应测试：start 发 token + 随机等待 1.6–4.2s（凭证留 10 分钟，一轮 5 测可能拖很久）；交卷 `board=best|avg` 记两榜 |
| POST | `/api/{chimp,num,seq}/{start,clear,end}` | 记忆三件套（chimp 数字翻牌 / num 验证码记忆 / seq 顺序记忆，共享引擎 `gq/games/memory.py`）：start 发谜面 + token，clear 服务端对答案（错 = 命 -1），end 主动收工结算 |
| POST | `/api/mines/new` → `/api/mines/click` | 扫雷（`gq/games/mines.py`）：雷图只在服务端、首击后才生成且避开首击 3×3，**四角永不布雷**（协议与回包不变）；点击服务端 flood fill，计时也在服务端；`diff=beg|inter|exp` 三难度 |

防伪 = 硬（判卷与记账全在服务端），结算走 `grant_solo` 过收益递减曲线；规格与计分见两模块 docstring。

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

房号共用：gomoku + ROOM_GAMES（spy/draw/duel/ddz/mj/lianli/liar）统一走 `alloc_code` 跨游戏避让（`gq/rooms.py::all_taken_codes`）、共用 `clean_game_rooms`（过期清理）与 `PRESENCE`（在线心跳）。被动离开的 60 秒宽限（`PASSIVE_GRACE`）由 state 轮询结算：到期才转移房主/删人。TTL：五子棋 3 小时；大厅/结算 10 分钟；卧底/画猜对局 5 分钟；手速对局 2 分钟；均从“最后动作或最后心跳”起算，观战轮询不计。
所有状态型响应统一走 `room_view()`：public 视图 + 心跳 + 观战名册 + 可接盘标记 + 弹幕。

---

## 收益递减（全局经济口径）

所有**重复性铸分口**统一过 `gq/points.py::grant_repeat`——五档收益递减 + R2 越阈 ×0.3 软衰减（系数唯一实现点 `soft_amount`）。各接口 `gain` / `ptsGain` / `bonus` 一律是**衰减后的实际到账**；`hardship: true` 只表示「本局已越过阈值、收益已降速」，前端文案为「今日收益已降速」。**不进曲线也不乘 R2 系数**：抽卡重复卡返分（消费返还）、迎新 180（一次性）、牌桌下注转移（玩家间搬运非铸造）。机制裁决与数值档位见 `docs/ISSUES.md` I-10 与 `gq/points.py` 模块头，本文不重复。

---

## 注册表游戏（`/api/{game}/*`）

游戏路由住在 `gq/games/<名>.py`，import 即自注册；app.py 只做兜底分发——POST `/api/{game}/{action}` 查 `routes` 表，GET `/api/{game}/state` 有 `state_fn` 走自定义、否则走 view+tick 通用形态（惰性 tick = 轮询即心跳）。两处都先过 maint 门。**端点清单与玩法规格以各模块 docstring / `_routes` 为准**；下面只留索引和散在各模块、值得集中的行为契约。

| 注册名 | 模块 | POST 路由（/api/<名>/*） | 注册表要点 |
|---|---|---|---|
| gomoku | `gq/games/gomoku.py` | create join move swap resign rematch leave chat takeover stepdown | 2 人对战；**room_game=False**（不进 ROOM_GAMES，房号避让单独补，注册门禁显式豁免 app.py:186）；state_fn；段位 gomoku_tier |
| spy | `gq/games/spy.py` | create join start describe vote skip again | 3–8 人、1–2 卧底；room_game=True；state_fn；段位 |
| draw | `gq/games/draw.py` | create join word stroke guess start next art react | 最多 8 人；room_game=True；state_fn；段位 |
| duel | `gq/games/duel.py` | create join arm click | 2 人；room_game=True；state_fn；对局 TTL 特例内建；段位 |
| ddz | `gq/games/ddz.py` | create join start bid play | 3 人；room_game=True；view+tick 通用形态（`shared_room_shell` 牌桌壳）；断线代打；段位 |
| mj | `gq/games/mj.py` | create join start act waits | 4 人半庄日麻；room_game=True；view+tick；bot_fill=True（断线代打 AI 在 `mj_ai.py`）；算役走根目录 `mahjong/` 库；段位 |
| liar | `gq/games/liar.py` | create join start play challenge | 2–4 人；room_game=True；view+tick；规格样例见下 |
| lianli | `gq/games/lianli.py` | create join start click | 2–4 人轮流消除计分；room_game=True；state_fn；段位 |
| gomokuai | `gq/games/gomokuai.py` | new move resign | 单人 vs AI（引擎封装 `gq/games/gomoku_ai.py` = rapfi）；room_game=False 不占房号；押注局仅 D3-5（D4 ×5 / D5 ×25，押金托管） |
| rogue | `gq/games/rogue.py` | new state play discard skip shop use open_pack reorder dex concede decks stakes packs challenges cc items items/buy | 商店 `next` 与兼容别名 `cashout` 进入无尽层时一次性记三章 +25 名义积分；终局统一按收益曲线实际发放 |
| stocks2 | `gq/games/stocks2.py` | order cancel favorite | 独立 10 万模拟现金与 T+1；每笔委托按累计成交额计佣，分片只收差额；首次行情/开户落盘 |
| farm | `gq/games/farm.py` | plant harvest steal redeem | 异步农场；GET state 提供地块、邻居、记录、榜单与签名请求令牌，写操作带令牌及地块版本；本金和实际收益分开结算 |
| breakout | `gq/games/breakout.py` | new end | 计数和分数服务端重算；前端 `secs` 为整局用时，掉命再次发球不重置 |
| stocks | `gq/games/stocks.py` | trade | **游戏股**：股价=游玩热度驱动（每小时收盘、信号=去重真实玩家数）；`side = buy/sell/short/cover` 积分直连、盈利过全站收益曲线、做空全额保证金涨破 2×p0 惰性爆仓；池子白名单 `data/stocks.json`，GET state 匿名可看盘，轮询即推进 |

肉鸽 `POST /api/rogue/reorder` 在盲注和商店可用，带本局 `token` 和 `pass/sig`。批量保存时传 `Order`（按触发顺序排列的全部小丑实例 `uid`），要求与当前持有实例一一对应；缺少、重复或含未知实例时返回 400，牌序不变。旧版 `{from, to}` 下标移位照常可用，成功仍返回 `{state, shop}`。

农场 `GET /api/farm/state` 可匿名查看公开规则，注册账号带 `pass/sig` 可获取本人地块与 `RequestId`；四个写接口必须携带该令牌及目标地块版本，重复相同请求返回原结果。`GET /api/leaderboard?board=farm` 返回 `Rows` 与认证用户的 `MyRank`。详情、排干和配置故障行为见 [FARM-PLAN.md](FARM-PLAN.md) 第 5 节。

游戏股 `GET /api/stocks/state` 每只股的行情项里，`act` = **实时**「近1小时活跃」（滚动 60 分钟、按该股 `signal_ids` 去重真实玩家数，2026-11-19 修：此前下发的是上次收盘快照，而收盘发生在整点刚开始、库里还没有本小时的行，导致财报恒为 0）；`actClosed` = 上一次收盘（即上一个**已走完**的小时）计入价格信号的人数，`base` = 该时段 14 天基线。**收盘只结算已走完的小时**：小时 H 的活跃在 H 结束后才进价格信号，当前小时不提前收盘。

共享牌桌 `ddz/mj/liar` 的 join：原 token 或验签后的相同 pass 均续原座，局中沿用手牌，大厅继续按既有换 token/房主规则处理。终局 `phase=over` 且原座已离场、宽限已过时，优先补回自己的空位并换发 token，不降为观战或占用另一空位；仅凭原 token 重进也保留该座位的账号绑定。

第二炒股旧部分成交委托的历史交割流水不全时，撤回余量并退冻结资金/股数。客户端直接 `cancel` 触发该迁移时，本次请求返回成功并保存；对已经持久化为“已撤”的委托重复撤单仍返回 400，不重复退款或解冻。

肉鸽 `state.hand[]` 新增稳定的物理牌标识 `cid`，原有 `r/s/enh/seal/ed` 含义不变；`play/discard/use` 仍按当前手牌下标提交，客户端不需要生成或回传 cid。改点、改色、复制与销毁的持久化及旧会话兼容见 `DATA.md`。

肉鸽 Voucher 信物（V1，2026-11-16）：**无新路由**——购买复用 `shop` 的 `buy` 动作（`arg=<voucherId>`，`shop.voucher` 为本店在售位，买了进 `state.vouchers` 本局永久生效、不可卖）；`state` 增量 `vouchers`/`consCap`，`shop` 增量 `voucher`/`rerollBase`，全场商品价格由服务端按清仓/清算折扣折算，前端不复算。effect 词表与休眠卡规则见 `rogue_core.py`「Voucher」段与 `docs/ROGUE-PLAN.md` V1。

肉鸽出牌限制改「0 分空过」+ Boss 重骰收紧（2026-11-17 用户拍板，**无新路由、回包增量**）：
① `POST /api/rogue/play` 在 The Eye（重复牌型）/ The Mouth（异型）下不再 400，改成**允许出牌、本手 0 分**，回包增量 `voided:true` + `voidReason`（带词条名与「本手 0 分」文案，`breakdown` 为空数组）。空过口径：照扣手数、牌进弃牌堆、补牌同正常出牌，但**不结算、不触发任何小丑/牌面/标签/词条效果、不计 `handTypeCounts`/`blindTypes`/`lastHandType`**（否则等于白送一次弃牌 + 每手成长型小丑的成长）。C1 挑战 `ban_hand_types` 仍是硬拒绝 400（挑战约束不放松）。`state.noPlay`（死局提示）随之收窄：只剩 The Psychic 手牌不足 5 张 / 挑战禁用牌型 / 手牌为空三种。
② `POST /api/rogue/reroll_boss` **只在商店（进 Boss 关之前）可用**，换的是下一关预告 `state.bossNext`（`bossReroll.{from,to}` 都是预告 id），**不再重算 `blindReq`、不碰 hands/discards** —— 进关时 `_advance_blind` 消费预告并一次性按新词条定格。旧口径在 Boss 关内也能换，会留下旧词条的手数/弃牌/发牌（实测 Needle 换掉仍只剩 1 手、Water 换掉弃牌仍 0、Manacle 换掉仍少发 1 张），用户实报「两个词条都生效」。`state.bossReroll.can` 在盲注阶段恒 false；`state.boss` 语义不变（Boss 关内才是当前词条）。

肉鸽赌注难度（S1，2026-11-17）：`POST /api/rogue/new` 增 `stake` 参数（缺省 `white`，未知 id 400；开局选定本局不可换），`POST /api/rogue/stakes`（公开只读，同 `decks` 口径）回八档 `{stakes:[{id,num,name,desc,effect,param,color}]}` 按 num 升序；`state` 增量 `stake`（当前档展开，旧会话兜底白档），`jokers[]` 增量 `stk`（永恒/易逝/租借贴纸）与 `pr`（易逝倒计时），商店货架卡带 `stk`、租借贴纸买入价由服务端钉 $1。累积式与全部引擎挂点见 `rogue_core.py`「Stake 赌注难度」段与 `docs/ROGUE-PLAN.md` S1。
补充包完整化（PC，2026-11-17）：商店 2 个补充包位（引擎 `pack_slots_of` = 2 + Voucher `pack_slots` 引擎位），`shop` 对象增量 `packs` 数组（各包位 `{key,slot,name,desc,kind,icon,cost,size,choose}`，未购前内容不下发；`pack` 保留为第一个在售包位的旧形状镜像）与 `pendingPackChoose`。买包复用 `POST /api/rogue/shop {action:"buy_pack", arg:<包位下标>}`（回包带 `pack` 内容展开 + `packChoose`）；开包 `POST /api/rogue/open_pack {token, arg}`，arg = 单下标（选 1，旧口径）或下标数组（Mega 选 2，去重 ≤choose）或 `skip:true`；内容按 kind 落位（消耗品进槽 / 小丑进小丑槽 / 扑克牌经 `extraCards` 加入牌组），拿的张数 < choose 也计一次 `packsSkipped`（wiki Red Card 口径）。新增 `POST /api/rogue/packs`（公开只读，同 decks/stakes 口径）回 15 包全表。包定义/权重/首包规则见 `data/rogue_packs.json` 与 `docs/ROGUE-PLAN.md` PC。

肉鸽牌组全量 / 标签全量（D2/T2，2026-11-17）：**无新路由**。`POST /api/rogue/decks` 仍回 16 行（normal + Balatro 15 套），`state.deck` 除原 `{id,name,desc,effect,param,color}` 外按需带 `start_vouchers/start_consumables/start_tags/boss_tag/build/no_interest/round_end_hand_money/round_end_discard_money/plasma/shop_spectral/blind_scale`（前端只用 `param`/展示字段与 desc）。标签仍走 `POST /api/rogue/skip` 返回 `{tags:[...]}`，`state.tags` 形状不变（id/name/desc/effect/icon）；`shop` 增量 `voucher2`（信物标签的第二张在售 Voucher，购买同复用 `buy`）与免费包位 `packs[].free:true`、免费小丑 `jokers[].cost=0`（按 `shopFreeIds`）。数据/词表/偏离见 `docs/ROGUE-PLAN.md` D2b/T2。

肉鸽幻灵全量（S2，2026-11-17）：**无新路由**。`data/rogue_consumables.json` 的幻灵扩到 19 行（Balatro 18 + 本站静音键），`POST /api/rogue/use` 继续用同一 `{token,uid,cards?}` 入口，新增 effect（`random_enhanced/apply_edition/rank_random/joker_negative/copy_joker_wipe/joker_edition_wipe/create_joker`）全部服务端权威；`state.consumables[]` 形状不变（仍带 `effect/param` 机器读集与 `sellV`，幻灵卖价 $2），`lastConsumable` 仍只记塔罗/星球。Spectral 包内容按 `weight` 加权（The Soul/Black Hole 0.3%）；The Soul 在无传奇小丑池时休眠（`requires.joker_rarity=legendary`，不进商店/包/起始注入）——**J2 落地 5 张传奇后自动点亮**，Jokerless 等 0 小丑槽挑战仍不点亮。数据/词表/偏离见 `docs/ROGUE-PLAN.md` S2。

肉鸽挑战全量（C1/C2，2026-11-17）：`POST /api/rogue/challenges`（公开只读）回 **21 行**，行序 = `data/rogue_challenges.json` 文件行序（wiki 20 个 + 本站 long_night）；每行 `{id,name,desc,icon,color,deck,stake,start,rules,goal}`。`POST /api/rogue/new {deck?,stake?,challenge?}` 不变（未知挑战 400）。`state.challenge` 为选中挑战快照，`rules` 可含 C2 新键（`no_hand_money/no_shop_jokers/all_jokers_eternal/debuff_played/chips_cap_money/card_enh/card_seal/card_enh_face/hand_size_base/hand_size_money_div/hand_size_money_step/discard_cost/price_step/face_down_chance/joker_lock_ante/ban_bosses/ban_tags/ban_packs/ban_consumables`）；`state.chWon` 仍为纯派生目标达成。数据/词表/偏离见 `docs/ROGUE-PLAN.md` C1/C2。

肉鸽图鉴效果百科（2026-11-17）：`POST /api/rogue/dex` 回包新增 `catalog`（**无新路由**）：`consumables` 50 条（塔罗22/星球9/幻灵19）、`enhancements` 8、`editions` 4、`seals` 4、`vouchers` 32、`tags` 24；每行 `{id,name,desc,icon}`，信物另带 `cost/tier`。小丑仍走 `all/dex` 的收藏记账；其余为纯展示百科，不做跨局解锁。前端图鉴弹层新增「小丑 / 消耗品 / 牌面强化 / 信物 / 标签」五个 tab。

肉鸽危机合约（CC，2026-11-17）：`POST /api/rogue/cc`（公开只读，同 decks/stakes 口径）回 `{debuffs:[11 行], buffs:[9 行]}`，行内 `{id,name,desc,icon,axis,category,points|cost,effect,param,kind}`（kind=来源列标注，前端弹层按它分流）。`POST /api/rogue/new` 增 `cc` 参数：`{debuffs:[...], buffs:[...], specialty:str}`（缺省/null = 不打合约，零漂移）；组合合法性由引擎 `cc_check` 统一 400——未知 id / 超 3 debuff 超 2 buff / 点数透支 / 同 axis 反向 / 同 category 重复 / `requires_buff` 依赖（偏科税→专精）/ 专精牌型不在基础 8 型 / start_joker 无空槽 / **挑战局禁选 CC**。`state` 增量 `cc`（`{risk, debuffs, buffs, specialty, left}`，没打合约/旧会话 = None）：risk =「合约 Lv.X」的 X = sum(debuff.points)；left = 剩余合约点（不返还、不换钱，只展示）。终局战报带「（合约 Lv.X）」后缀，`log_play` extra 增 `cc_risk`/`cc_specialty`。effect 词表与全部引擎挂点见 `rogue_core.py`「危机合约 CC」段与 `docs/ROGUE-PLAN.md` §8.2.3。

肉鸽稀有度权重 / 小丑全量落地（J1/J2，2026-11-17）：**无新路由、无回包形状变更**。商店 2 小丑位、Buffoon 小丑包、Riff-Raff/Top-up 造卡、免费小丑标签的抽取改为服务端 seed 派生的两级权重（稀有度档 `meta.rarityWeights` 70/25/5/0 → 档内卡级 `weight`）；The Soul 指定传奇不受全局 0 限制。会话新增 `rarityW` 快照（旧会话缺字段 = 默认权重），不改变任何现有接口字段。**同一批 J2 数据落地**：`data/rogue_jokers.json` 84→**150** 张（61/64/20/5），`POST /api/rogue/dex` 的 `all` 由 84 条变 150 条（每行形状仍是 `{id,sticker,name,desc,rarity}`）；`/api/stickers` 的 `list` 由 104 条变 151 条（卡池4 106-152）；旧 84 张效果与数值零变化。权重口径/66 卡映射/贴纸分配/偏离见 `docs/ROGUE-PLAN.md` J1/J2。

肉鸽道具系统（IT，2026-11-18）：**新增两条路由**。`POST /api/rogue/items`（按通行证身份，匿名 403）回道具商城 `{items:[{id,name,desc,icon,rarity,price,effect,param,droppable,kind:"item"}], owned:{id:count}, pts}`（库存与积分为服务端权威快照；effect/param 虽下发但效果全部服务端权威，前端只展示）；`POST /api/rogue/items/buy {id}` 扣积分 + 库存 +1（同一 LOCK+save_state 事务，`economyLedger 'rogue_items' Recovered` 记账），回 `{id, count, owned, pts}`；积分不足 / 未知道具 / 库存满（每种上限 9，`meta.cap`）400，匿名 403。`POST /api/rogue/new` 增 `item` 参数：携带道具开局（单次最多 1 个；未知 id / 挑战局带道具 / 库存 0 一律 400；**开局成功才扣库存**，同一事务）——`state` 增量 `item`（携带道具展开 `{id,name,desc,icon,rarity}`，没带/旧会话 = None）与 `drop`（终局掉落展开，没掉 = None），`play`/`concede` 终局回包 `state.drop` 同源；掉落判定在终局结算由服务端在本局 seed 上派生（打穿主局 35% / 普通打完一局 15% / 认输与弃局不掉），掉落写账号库存 `passes.pid.rogue_items`，战报带「掉落：xxx」，`log_play` extra 增 `item/drop`。effect 词表与全部挂点见 `rogue_core.py`「道具 ITEM」段与 `docs/ROGUE-PLAN.md` §8.2.4。

肉鸽难度奖励层（RW，2026-11-18）：**无新路由**。终局结算（`play`/`concede` 的 `over` 回包与 `GET /api/rogue/state`）`state` 增量 `rewards`（本局达成的首通行 `[{key, pts, first}]`：`first=true` = 本次首通已发分、`first=false` = 重复通关只展示不发；没达成/旧会话 = `[]`）与 `pure`（纯净局布尔：白赌注 + 无挑战 + 无合约 + 无道具）。首通口径（服务端 `_settle_over`，只在自然终局结算，认输与弃局不发）：赌注打穿主局且 num≥1 发 `stake:<num>`（红+20/绿+50/黑+70/蓝+90/紫+120/橙+160/金+220，白色不发）；挑战目标达成发 `challenge:<id>`（按 `data/rogue_challenges.json` 每行 `reward_pts`：60/100/150 三档）；危机合约 risk≥1 且 depth≥4 发 `cc:<risk>`（Lv1 +20 / Lv2 +40 / Lv3 +80 / Lv4 +120 / Lv5+ 统一 +200 记 `cc:5`）。首通为一次性积分**不进收益曲线**（同迎新口径），账本 `passes.pid.rogue_rewards={key:1}` 与发分同一事务，`economyLedger 'rogue_rewards' Issued` 记账；重复通关只拿基础 earned 曲线结算。`POST /api/rogue/challenges` 行与 `state.challenge` 增 `reward_pts`（开局页「首通 +N」）。掉落（IT）掉率不变，uncommon 占比 = 25% + difficulty×8%（封顶 65%），difficulty = stake_num + cc_risk（挑战局按 reward_pts 档位 60→1/100→2/150→3）。终局战报高难局带「高难局[赌注X·挑战·名·道具]」与「首通+N / 首通已领」标记，纯净局不带标记；`log_play` extra 增 `stake/challenge/pure`。奖励表/成就/统计键见 `rogue_core.py`「难度奖励层 RW」段与 `docs/ROGUE-PLAN.md` §8.2.5。

肉鸽 `state.poolLeft` 统计普通商店候选中尚未上架且未持有的小丑。稀有度或单卡权重为 0 的牌不计入，禁止普通货架售出小丑的挑战返回 0。可上架的新牌耗尽后，下一次开店或重掷可从已见但未持有的可上架小丑中补货。

肉鸽 `state.BlindReward` 是服务端结算同源的基础过关现金，不含利息、剩余手数等奖励。The Pillar 当前已削弱的明牌在 `state.hand[]` 带 `Debuffed:true`，面朝下仍只下发 `{fd:true}`。挑战启用 `no_skip` 时，`POST /api/rogue/skip` 返回 400，局面保持原样。

肉鸽 state 只读计数补记（2026-11-17）：`state` 增 `cardsAdded`（本局 `extraCards` 张数，Hologram 的 `xgrowth.on=cards_added` 计数；前端小丑气泡「本局 · 牌组新增 N」只读展示，不参与算分，也不改变既有字段）。

### 行为要点（散在源码里的跨请求契约）

**gomoku**：state 返回 `you` 字段告诉客户端自己是黑是白，颜色以此为准（本地 localStorage 只是缓存）。座位规则：主动退位/离开立即释放；被动离开（关页、断网）保留 60 秒，超时或 60 秒没动静可顶（注册观众 `takeover` 接盘）；被顶者降级为观战名牌，可再接回。房间按 `max(最后动作, 双方座位最后轮询)` 计时，双方都静默 3 小时才回收；上限 24 间。投降（`resign`）只有对手在场才允许。**`seatPass` 经 `specs` 透传，退位接回不断绑定。**

**gomoku 心跳**：`PRESENCE` 内 `tk`/`leftT` 按 **token** 记账，`black`/`white`/`leftB`/`leftW` 只是 `room_view` 按当前座位 token 重算的派生缓存。投降/接盘/弹幕冷却都查 token，**换边（swap）、再来一局都不需要搬心跳，也不会把上一个主人的在线状态算到新主人头上**。

**duel**：按到达**服务端**的时间排名，<50ms 判抢跑；名次奖励 1/2/3 名 +10/6/4，其余 +2，每天 10 轮。

**spy**：describe 全员交齐同时亮（同文拒收，改稿释放旧说法）；投票隐藏、放逐亮身份。倒计时 describe 90s / vote 60s，由 state 轮询惰性执行（`spy_tick`）——describe 超时记「未提交」直接开投，vote 超时按弃权；在场 <3 立即解散（`winner=None`，`endReason="short"`，不计积分）；连续两轮平票 `endReason="tie"`。**结算只计在场者**（`left` 为假，含已出局者）；主动离开或宽限内被动离开的人**完全不发分**：不记 `sp_n`/`sp_w`、不进 `_gains`、不上战报。奖励：胜方 +8 / 卧底胜 +12 / 败方 +2，每天 5 局；词对每次开局重读 `data/spy_words.json`。**迎新礼包**：注册送 180 分**每个 IP 每天只发一次**（`state.welcomeIP`），堵「注册→退→匿名玩→再注册」的刷分循环。

**draw**：state 只发 `since` 之后的笔画**增量** + 权威 `strokesLen`；同一 `seq` 被原地覆盖后，游标已越过它的观众会收到该 `seq` 的**终态补笔**。`stroke` 响应带权威 `len`，客户端失步就全量重拉（`drwReconcile`）；`drwPostStroke` 是串行队列，别改并发 POST（会乱序丢笔画）。猜词空格/大小写不敏感、命中即记分，当前在场且非画师的玩家全部命中才提前收轮；离场者历史命中不占活跃猜题名额；**已离场（`left`）者一律 403**。奖励：猜者 +8 / 画者 +6，每天 15 轮；坐标 0–1000 归一化，服务端不存像素；词库 `data/draw_words.json` 每次开局重读。作品存档（`art`）与作品反应（`react`，赞/踩聚合计、不折算积分）随轮次存、跟房间同生命周期。

### 骗子酒馆（liar，2026-11-12）——新游戏的规格样例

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
