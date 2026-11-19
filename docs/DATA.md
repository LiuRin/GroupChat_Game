# 数据层说明

> 只讲结构和字段。**原始聊天数据怎么来的**看 `资料/聊天记录导出-2026-11-05/README.md`（导出方自己写的字段表，权威）。

## 一、`state.json` —— 全部运行时状态

单个 JSON 文件，`app.py` 用全局 `LOCK` 串行读写，`save_state` 用线程唯一 tmp 名 + `os.replace` 原子替换。
**不进 git**（含密码哈希和座位 token）。删掉它 = 全站恢复到出厂状态，账号和图鉴全没。

### 顶层

| 键 | 类型 | 说明 | 会不会自动出现 |
|---|---|---|---|
| `passes` | dict `pass_id -> 通行证记录` | 积分 / 图鉴 / 生涯统计，**登记记账的主体** | 首次 `/api/pass/boot` 时建 |
| `users` | dict `uid(小写) -> 账号` | 账号体系，绑定 pass | 注册时建 |
| `messages` | list | 首页留言（`text`/`card`/`comments`，2026-11-05 起另存 `pid` 作者通行证；同日起可有 `sticker` 字段=发帖人图鉴里的表情 id） | 启动即存在 |
| `hidden` | list | 隐藏的首页模块 id（如 `closer`） | 启动即存在 |
| `scores` | list | 反应力成绩（`name`/`ms`/`ts`…），上限 300 | 启动即存在 |
| `reports` | list | 全局战报环形缓冲，**只留 40 条**，`{t, txt, pid}`（txt 是事件时的名字快照，匿名显示 `无名氏·pid尾4`，读取时由 `/api/reports` 用当前名字重渲染；pid 用于点名字看公开档案，旧数据可能没有） | 第一次有事件时建 |
| `gomoku.rooms` | dict `房号 -> 房间` | 五子棋房间 | 建房时建 |
| `draw.rooms` | dict | 你画我猜房间 | 同上 |
| `spy.rooms` | dict | 谁是卧底房间 | 同上 |
| `duel.rooms` | dict | 手速对决房间 | 同上 |
| `ddz.rooms` | dict `房号 -> 房间` | 斗地主房间（`shared_room_shell` 壳） | 建房时建 |
| `mj.rooms` | dict | 璃魂麻将房间（同壳；AI 补位局的 bot 座位也在这） | 同上 |
| `lianli.rooms` | dict | 连连看房间（同骨架，自带 `gameNo` 轮换字段） | 同上 |
| `stocks` | dict `market` / `ports` | **游戏股**（2026-11-14 重写）：`market` = `{股id: {price, bucket(小时桶), day, open, hist[240], bema[24]同时段基线, hema长期人气, anchor, act, base}}`；`ports` = `{pass_id: {shares, cost, shorts{n,m,p0}, realized, trades, opened}}`——积分直连无现金字段；池子/引擎参数在 `data/stocks.json` 白名单 | 首次进炒股页初始化；旧模拟盘（带 cash 的端口）首触时清零留档 `_backup/` |
| `gomokuai.sessions` | dict `会话id -> 会话` | 五子棋人机会话（TTL 3h 对齐 gomoku 房；押注局押金创建时已扣） | new 时建 |
| `stocks2` | dict `market/ports/orders/dragon_acc` | 第二炒股独立模拟市场与 10 万初始现金；委托累计金额及计佣字段见下 | 首次行情/开户时建 |
| `hb` | dict `day` / `left` | 当日官方红包池：日期 + 剩余额度（每日按 `POOL_DAILY` 重置） | 启动/换日时建 |
| `maintenance` | dict `游戏名 -> {on, reason}` | 每游戏维护开关（`ops.py maint <game> on\|off`；on 时该游戏接口返回维护文案） | `ops.py` 设置时建 |
| `scores_avg` | list | 反应测试平均榜（5 轮取平均，防单轮手气） | 提交平均成绩时建 |
| `welcomeIP` | dict `IP -> 日期` | 迎新礼包每 IP 每日一次的防刷记账（I-23） | 首次发放迎新时建 |
| `rogue.sessions` | dict `token -> 会话` | 肉鸽牌局会话（单人；TTL 3h、`MAX_SESSIONS` 淘汰最久；牌堆/等级/小丑/消耗品等紧凑局面，schema 见 `docs/ROGUE-PLAN.md` §5） | 开局时建 |
| `rogue.dex` | dict `pass_id -> [jokerId]` | 肉鸽收藏图鉴：买过的小丑 id（只增不减，图鉴按它点亮） | 首次买小丑时建 |
| `farm` | dict | 异步农场的地块、每日偷取额度、个人记录、请求幂等记录、战报限流及按日经济汇总；本金冻结在地块中 | 旧账本兼容，使用时填充 |
| `economyLedger` | dict | 全站积分按日和来源聚合：`Version`、`StartedAt`、`Coverage`、`Days`；各来源记录实际发分 `Issued`、回收 `Recovered`、退款 `Refunded` 和本金冻结/释放 `Frozen` / `Released` | 第一次有积分变动时创建，历史不回填，覆盖默认未核实 |

### 肉鸽物理牌与旧局迁移（2026-11-16 复审补修）

- `hand/deck/discardPile` 中每张牌带稳定 `cid`；基础牌用初始 `r:s`，复制牌用 `x:N`。`r/s/enh/seal/ed` 是可修改的牌面属性，动作仍按手牌下标提交
- `extraCards` 保存复制牌及其独立 `cid`；`cardMods[cid]` 保存该张牌的改点、改色、强化与销毁。新局创建即写 `cardIds=True`，每个新制销毁项只标记一个身份（`removed=True, removed_n=1`）
- 旧局没有 `cardIds`，旧 `cardMods` 按可变牌面共享，不能把 `removed/removed_n` 直接展开成物理销毁。迁移依据完整的 `hand/deck/discardPile` 存续牌分配独立身份，未分配的基础牌或复制牌身份才标记永久销毁，最后写 `cardIds=True`
- 迁移保留存续牌数量与当前牌面，避免“改点后销毁，再复制同面牌”耗尽身份池；后续 JSON 往返、洗回与跨盲注重建不复活已销毁牌。旧版未记录的改牌原始来源不能精确还原
- D2 牌堆构成改造（2026-11-17）：`base_cards(session)` 是基础牌唯一来源——normal 52 张 r:s；abandoned 40 张（去 J/Q/K）；checkered 52 张（26♠+26♥，同面两副本，cid=`bN`）；erratic 52 张（点数/花色由 `seed` 派生，cid=`bN`）。`deck_total`/`ensure_card_ids`/`_new_deck` 全部走它，销毁按 cid 逐张扣（同面副本不连坐）

`antePlayed` 按 `cid` 记录同章已正常打出的物理牌，计分完成后才追加，新章开始时清空。旧局继续记录后续出牌，旧版本已经漏记的牌无法还原。正常达标或骨头保命过主线最终 Boss 都写 `cleared3`。

### 第二炒股委托兼容（2026-11-16）

`stocks2.orders[oid]` 的 `filled_amount` 是累计成交额，`commission_paid` 是本委托已付佣金；分片只扣累计应付佣金与已付额之差，买单 `frozen` 保留未成交本金及剩余佣金。`ports[pid]` 保存可用 `cash`、卖出待日切 `frozen_cash`、持仓、费用与最近交割流水。

旧在途委托缺累计字段时，用保留的交割流水补齐；流水已截断则撤余量、退回 `frozen` 或未成交股数，`note` 写明原因，不猜历史费用或追溯退款。直接撤单触发迁移时也保存该次退款/解冻并返回成功；重复请求不会再次返还。

### 骗子酒馆 `liar.rooms[code]`（2026-11-12）

首次建房由共享 `game_rooms` 创建，积分与成就沿用现有通行证档案。房间公共字段与牌桌壳一致：`code/created/activity/host/status/phase/players`；`players` 保留 `token/name/pass/score/left` 等共享字段

| 字段 | 含义 |
|---|---|
| `players[].alive/shots/bullet` | 本局是否存活、已击发次数、隐藏的子弹膛位 1～6；`bullet` 永不下发，整局保持不变 |
| `hands` | 座位 token → 私有手牌，20 张唯一牌号，每轮给存活玩家各 5 张 |
| `round/tableRank/turn/turnEndsAt` | 轮数、桌面 A/K/Q、当前座次、截止时间（存储为秒） |
| `last` | 上一手 `seat/cards`，只公开座次和数量，质疑后公开牌面 |
| `reveal/revealEndsAt` | 已公开的验真与判罚结果、展示截止时间；下一轮清空结果 |
| `winner` | 最后存活者座次，未结束为 null |
| `revision` | 动作版本号，开局与玩法推进递增，不随轮询增加 |
| `lastCaller/challengeStreak` | 最近一次实际质疑者座次及连续质疑次数，跨轮保留，换人重新计数，新开局清零 |
| `players[].gain/hardship` | 本局实际奖励与收益降速标记，新开局清零，玩家本人通过 `You.Gain/Hardship` 获取 |
| `log` | 最近 30 条局内记录，只记录公开行动与质疑结果 |

复用 `LOCK → load_state → save_state` 与房间 TTL。局中固定座位，不删除淘汰者或离线者的行，保证座次稳定；再开局才清理已离场玩家。终局复用 `grant_daily/add_report/log_play/check_ach` 结算；胜者基础 +8，败方 0，前 10 次获胜后按全站规则收益降速，实际奖励保存在玩家 `gain/hardship`，仅本人视图返回

### 通行证 `passes[pass_id]`

`pass_id` = uuid hex（32 位），签名 = `HMAC-SHA256(SECRET, pass_id)`，两者配对存在前端 `localStorage.gq-pass`。
**服务端只信这一对**，伪造需要 `SECRET`。

| 字段 | 含义 |
|---|---|
| `pts` | 积分余额 |
| `owned` | 已拥有的表情包 id 列表（`"01"`~`"76"`，40 已下架） |
| `day` | 当天日期 `YYYY-MM-DD`，用来判断日额度是否需要重置 |
| `earn_day` `earn_nominal` | **收益递减曲线**（2026-11-06 曲线批）：记账日 + 当日**名义**收入累计（按游戏本该给的分算，不是实际到账）。换日清零，老记录缺字段自愈。发放规则见 `docs/ISSUES.md` 第七节归档 I-10 行与第一节第 8 条（数值回调） |
| `gk` `rx` `du` `sp` `dw` | **当天已用次数（阈值，R2 2026-11-08）**：五子棋 15 / 反应力 30 / 手速 30 / 卧底 15 / 画猜 45（2026-11-06 曲线批统一 ×3）。越过阈值**不再到点归零**，而是该渠道应得值 ×0.3 向下取整（1 分渠道自然归 0） |
| `dz` `mj` | 斗地主 / 麻将当天已用次数：阈值 10 / 6 局（曲线批**刻意未 ×3**——兼作下注流量闸），越阈同样 ×0.3 衰减 |
| `gkai` | 五子棋人机当天奖励次数（墙 15/天，走曲线）；另有 `gkaiBetDay` / `gkaiBetN` = 押注局每日 3 局计数（换日清零） |
| `solo_day` `solo_pts` | **已废弃死字段**（原「单人共享日预算 100 分」记账；I-10 取消 `SOLO_DAILY_PTS` 后代码不再读写，老记录可能残留） |
| `liar` | 骗子酒馆当天获胜奖励次数，随 `day` 跨天清零；前 10 次胜者基础 +8，之后按全站规则收益降速 |
| `ll` | 连连看当天有奖励的结算次数，随 `day` 跨天清零；前 10 次按正常名次奖励，越过阈值按 0.3 衰减；全员零分局不发名次奖励、不计次 |
| `wk` | 周键 `YYYY-Www`，小测加分每周一次 |
| `lastVisit` | 上次访问日；每日首访 +5 **只发给注册账号**（2026-11-07 拍板）。匿名通行证只读：不发首访分、不更新此字段、`bonus` 恒 0。R2（2026-11-08）：同一天重复 boot 视为越过阈值 → 应得 ×0.3 向下取整（+5 变 +1），不再「重复 boot 一分不发」 |
| `migrated` | 老 localStorage 图鉴是否已迁到服务端（一次性） |
| `name` | 最近一次在房间里用的名字（给战报/排行榜显示用） |
| `quiz_card` | 最近一次小测结果卡 id，**每次完成都覆盖**（重测以最近一次为准），`null` = 没测过 |
| `ach` | 已解锁成就 id 列表 |
| `rogue_items` | **肉鸽道具库存**（IT，2026-11-18）：`{item_id: count}`，每种上限 9（`rogue.ITEM_CAP`，`data/rogue_items.json` meta.cap 同口径）。积分购买（`POST /api/rogue/items/buy`，扣分+库存+1 同事务）、开局携带消耗（`POST /api/rogue/new {item}`，开局成功 -1）、终局随机掉落 +1（打穿主局 35% / 普通打完 15%，认输/弃局不掉）。不可交易、不可赠送；老记录无该字段 = 没买过，购买/掉落时 `setdefault` 补表 |
| `rogue_rewards` | **肉鸽难度首通账本**（RW，2026-11-18；v4 扩展 2026-11-19）：`{key: 1}`，key 形如 `stake:7` / `challenge:blast_off` / `cc:5`（合约 Lv5+ 统一记 5）/ `deck:<deckId>`（v4 牌组精通）/ `pure`（v4 纯净局）/ `drop:8/12/16`（v4 深度里程碑保底掉落，到达即记）。终局结算 `_settle_over` 查 key → 发分（`pts` 直接加，**一次性不进收益曲线**，`economyLedger 'rogue_rewards' Issued` 同步记账）→ 记 key，三步同一 LOCK+save_state 事务；只在自然终局结算（认输/弃局不发不记），重复通关只展示不发。老记录无该字段 = 没领过任何首通；没有可发的首通时**不建空表**（零漂移）。**v4 高难重复津贴不走本表**：金赌注 +150 / 银挑战 +80 / 金挑战 +200 / 彩虹挑战 +400 / 合约 Lv6+ +20×风险，由引擎 `difficulty_bounty_keys` 每次达标局派生、直接发、不去重，合计走新账本分类 `economyLedger 'rogue_bounty' Issued`；多阶段 Boss 迎战奖 `30×phaseClears` 同走 rogue_bounty | |
| `cosmetics` | 装扮 / 佩戴槽字典（I-02 槽位模型，I-12 扩到三槽）：`{avatar, nameplate, badge}`——头像贴纸 id / 戴着的铭牌成就 id / 戴着的普通成就 id，缺项 = 没戴。老记录 `setdefault` 自愈补空表；佩戴值必须是**已解锁**成就，校验在 `points.set_appearance` |
| `honor` | **荣誉标识**（2026-11-15 荣誉底座）：`{"c":"violet","pre":"star","post":"crown","t":"内测老兵"}`——名字颜色 / 前缀符号 / 后缀符号 / 称号，四项独立可缺。**只能后台写**（`ops.py honor`），用户侧 `/api/pass/appearance` 不开放；缺项或不合法一律不下发，全部为空时按"没荣誉"处理。校验与清洗在 `points.set_honor` / `points.honor_of`，白名单与清洗口径见下 |
| `st` | **生涯累计**，见下 |

`honor`（荣誉标识）细节，2026-11-15：

- 四个键：`c` 颜色令牌、`pre` 前缀符号令牌、`post` 后缀符号令牌、`t` 称号文本（最多 8 字）。
- 颜色白名单 `HONOR_COLORS` = `amber` / `violet` / `mint` / `sky` / `rose` + 铭牌档位色 `bronze` / `silver` / `gold` / `rainbow`（对应前端 `.nmc-<token>` 类）。后四色也可由「佩戴铭牌」自动派生：`honor_of` 读 `cosmetics.nameplate` → `ACH_TIERS` 档位，缺省颜色 = 档位、缺省前缀 = `✨`；后台 honor 显式给的 `c` / `pre` 覆盖铭牌默认值。**纯铭牌派生带 `"src":"nameplate"`**，前端 `syncHonor` 跳过揭幕（仅后台 honor 才弹「站主授予」）。
- 符号白名单 `HONOR_SYMBOLS` = `star ✦` / `spark ✧` / `glow ✨` / `crown ♛` / `fire ⚡` / `flask ⚗` / `heart ♥` / `leaf ❀` / `note ♪` / `gear ⚙` / `flag ⚑`。**存的是令牌**（`"pre":"star"`），下发给前端时才是字符（`"pre":"✦"`）；多数用单字符 glyph，`glow ✨` 是铭牌默认前缀（用户 2026-11-17 指定），宽度略宽但只出现在名字前。
- 称号清洗：只留可打印字符、去掉 `<` `>`、裁到 8 字，防注入 + 防撑破座位名。
- **写入口只有一个**：`ops.py honor <key> --color/--pre/--post/--title/--clear`，加 `--live` 可**不停服热改**（服务每请求重读 state，写后读回确认 + 自动重试）。`set_honor` 对非法颜色/符号**直接拒绝**（不静默降级），后台打错命令要能看出来。
- 下发位置（都是 `honor_of` 的出参，前端 `js/room.js:nameHtml` 渲染）：留言/评论行 `h`、`/api/reports` 行 `h`、`/api/leaderboard` 行 `h`、`/api/rooms` 数组 `hons`、`/api/pass/boot` 的 `honor`（自己）、`/api/pass/profile` 与 `/api/pass/pub` 的 `honor`（档案/群友）。各游戏视图里玩家 dict 也带 `h`（gomoku 为 `blackH` / `whiteH`）。
- 装饰规则：**佩戴铭牌 = 名字按档位变色 + ✨ 前缀**（2026-11-17）；后台荣誉的显式颜色/前缀优先于铭牌默认值；颜色只染名字本身，不整行染色；不单靠颜色表达身份（颜色总与前后缀符号或称号 tooltip 同时出现）。

`st`（只增不减的终身统计，成就和段位都从这里算）：

| 字段 | 含义 |
|---|---|
| `gk_w` / `gk_l` / `gk_d` | 五子棋胜 / 负 / 平 |
| `duel_best` | 手速最快毫秒数（`st_min` 取最小）。**两种口径混存**：`rt`=本地反应时（不含网络），`arrival`=到包值（含上传延迟），见下方口径说明 |
| `duel_best_cal` | `duel_best` 的口径标记：`rt` / `arrival`。**缺失 = 补偿上线前的老纪录，按 `arrival` 解释**（不要默认当成 rt） |
| `duel_best_rt` | 仅 rt 口径的最佳值（补偿上线后才写；老纪录不换算、不写这个字段） |
| `duel_week_best` / `duel_week_best_cal` / `duel_week_best_rt` | 本周最快的值 / 口径标记 / rt 口径最佳，跨周（ISO 周）清零 |
| `sp_w` / `sp_n` | 卧底胜场 / 总场 |
| `liar_w` / `liar_n` | 骗子酒馆获胜 / 完整终局参与次数 |
| `liar_caught` / `liar_challenge_streak` | 累计识破谎言次数 / 同局连续发起质疑的生涯最高次数 |
| `liar_survive5` | 同局第五次击发后仍存活的次数；用于「耐活王」，当场解锁且后续出局不撤销 |
| `dw_g` / `dw_p` | 画猜猜中次数 / 当画师被猜中次数 |
| `gacha_n` / `gacha_ssr` | 累计抽卡次数 / 抽到 SSR 次数 |
| `rogue_best_depth` | 肉鸽牌局最深抵达层数（终局 `st_max`；`board=rogue` 榜单排序键；成就「不下班的人」≥14） |
| `rogue_clear3` | 是否打穿过三章（击败第 3 章 Boss，终局 `st_max=1`；成就「第一次掀桌」） |
| `rogue_max_hand` | 单次出牌最高分（每手更新会话 max，终局 `st_max`；普通成就「爆分选手」≥5000；铭牌银「百万亿俱乐部」≥100 万亿 / 金「垓秒之外」≥1 垓 / 彩虹「可观测宇宙的序章」≥1 秭） |
| `rogue_stake_clear` | 打穿主局时的最高赌注 num（RW，2026-11-18；终局 `st_max`，**只在打穿主局 `cleared3` 且非认输时写**，白色记 0；成就「加档起步」≥2 /「紫到发光」≥5 /「金光护体」≥7） |
| `rogue_challenge_done` / `rogue_challenge_done_n` | 已完成挑战 id 去重列表 / 数量（RW；终局写入，完成口径 = 目标达成 `chWon` 且自然终局非认输；成就「挑战常客」≥5 /「挑战专业户」≥10 /「挑战全制霸」≥20） |
| `rogue_cc_risk_best` | 历史最高危机合约风险等级（RW；终局 `st_max`，**只在自然终局且合约局写**，认输不算；成就 v4 五档「合约接单」≥3 铜 /「合约顶配」≥5 银 /「风险鉴赏家」≥9 金 /「为风险而生」≥13 彩虹） |
| `rogue_chal_tier_n` | **v4（2026-11-19）**：按挑战难度档的去重完成数 `{"bronze":n,"silver":n,"gold":n}`（tier 读会话 chDefs 快照，缺失按 normal；自然终局 + 目标达成才计；成就「青铜/白银/黄金挑战赛」6/5/6 全清） |
| `rogue_challenge_all` | **v4**：全部 21 个挑战通关时置 1（成就「彩虹大满贯」） |
| `rogue_crown_stake_cc` | **v4**：金色赌注 + 合约 Lv5 同一局打穿主局时置 1（成就「戴冠上桌」彩虹） |
| `rogue_deck_clear` / `rogue_deck_clear_n` | **v4**：打穿主局时的牌组 id 去重列表 / 数量（成就「全牌组制霸」16 套全收；牌组精通 +30/套按 `rogue_rewards` 的 `deck:<id>` key 防重复） |
| `rogue_pure_clear` | **v4**：纯净局（白赌注+无挑战+无合约+无道具）打穿主局时置 1（成就「纯净主义者」银；首次 +100 走 `rogue_rewards` 的 `pure` key） |
| `rogue_max_hand_pure` | 纯净局的最高一手（RW，2026-11-18 预埋）：终局 `st_max`，只认纯净局（白赌注 + 无挑战 + 无合约 + 无道具）。**当前 1e14/1e20/1e24 三枚成就仍读 `rogue_max_hand` 不区分纯净局**；后续要排除非纯净局时把 conds 切到本键（只改 points.py 三行），口径见 `docs/ROGUE-PLAN.md` §8.2.5 |

**手速 `duel_best` 口径（2026-11-07）**：拍板口 10 的延迟补偿上线后，新纪录写入前端本地反应时 `rt`
（不含网络往返），而补偿前的老纪录是「到包值」`arrival`（服务端收到点击的时刻 − 绿灯时刻，含上传延迟）。
两者混存在同一字段，数值不可直接比。

- **老数据不能换算**：到包值里混着每次不定的上传延迟，服务端没有逐次延迟数据，减一个常数只会造出假纪录 → 因此保留原值、只打口径标记，**不清空、不重写任何玩家纪录**。
- 写入口径规则（`gq/games/duel.py`）：`duel_best` 仍是两种口径的最小值；只有真正刷新纪录时才同步写 `duel_best_cal`；`duel_best_rt` 每次 rt 口径有效点击都会 `st_min`。周榜同理（`duel_week_best_*`）。
- 读出口径（`gq/games/duel.py:duel_board_row`）：`/api/leaderboard?board=duel[&span=week]` 每行带 `cal`，缺标记按 `arrival` 下发。
- 展示口径（`js/boot.js` 手速榜与个人战绩、`js/cover.js` 封面）：逐行加注「本地计时 / 含网络延迟」，榜单仍按毫秒值排序——同口径内可比，跨口径的差异玩家一眼能看见，不再出现「突然变快」的错位。

### 账号 `users[uid]`

| 字段 | 含义 |
|---|---|
| `hash` / `salt` | PBKDF2-SHA256，6 万轮（`PBKDF2_ITERS`），盐 16 字节 hex |
| `display` | 原始输入的 ID |
| `name` | 展示名（群里叫的那个） |
| `pass` | 绑定的 `pass_id`（登录后领回同一份积分和图鉴） |
| `created` | 注册时间戳 |

> `uid` 规则：`^[A-Za-z0-9_]{3,16}$`，存储时小写化，所以大小写不敏感、不能重名。

> **改名/改密码（2026-11-14）**：`/api/auth/profile` 改 `name` 时**同时**写 `users[].name` 与
> `passes[pass].name`——`pass_display` 先读通行证档案名（建房/入座会写它），只改 `users` 会出现
> 「改完名字没变」。改密码只换该账号的 `salt`+`hash`（同一套 PBKDF2 参数，`PBKDF2_ITERS` 不动），
> `pass` 不变。

### 房间（八个游戏共用骨架）

八个游戏有房间：`gomoku` / `draw` / `spy` / `duel`（老四家）+ `ddz` / `mj` / `lianli` / `liar`（注册表批）。

共用字段：`code`（4 位房号，**跨游戏全局去重**，走 `alloc_code`）、`created`、`activity`（过期判定用）、`host`（房主 token）、`status`、`players[]`。

`players[]` 每项：`token`（32 位，**服务端持有，不下发**）、`name`、`pass`（可空）、各游戏自己的分数/角色字段。共享游戏另有 `left`/`left_at`/`grace_until`/`was_host`：主动离开零宽限，被动离开（`pagehide` beacon）留 60 秒宽限，随玩家行落盘。

各游戏专属：

- `gomoku`：`black`/`white`/`blackName`/`whiteName`、`turn`、`board`（15×15，0 空 1 黑 2 白）、`last`、`moves`、`winner`、`winline`。按 `max(最后动作, 双方座位最后轮询)` 计时，双方静默 3 小时回收；上限 24 间。
- `draw`：`round`、`phase`、`painterIdx`、`word`、`strokes`（`{seq, color, width, pts[]}`，坐标 0–1000 归一化）、`clearSeq`、`roundEndsAt`、`feed`、`log`、`correctToken`、`_touchTick`/`_touchSeen`（每个座位已看到的补笔 tick）/`_touchLog`（被原地覆盖的 `{seq, tick}`，**同 seq 只留最新一条**，按最小已读游标裁剪）。
- `spy`：`round`、`words`（词对）、`players[].role/word/alive/left`、`desc`、`roundDesc`、`votes`、`result`、`winner`、`endReason`（`null` / `"short"` 人数不足 / `"tie"` 连续平票，已结束且无胜方时区分文案）。
- `duel`：`round`、`goAt`（服务器时间戳，客户端倒计时用）、`clicks`（token → 到达毫秒）、`results`。
- `ddz` / `mj` / `liar` 走 `gq/rooms.py::shared_room_shell` 壳（`hands`/`bets`/`phase` 等玩法字段见各自模块与 `docs/ISSUES.md` 第六节的批次规格表；骗子酒馆字段表见上节）。

### 内存态（不落盘）

`PRESENCE`：房号 → 在线心跳、观战名册、弹幕、五子棋离开标记。轮询即心跳；五子棋主动退出标离开，被动关页只把关闭时刻写进房间 `activity`（落盘，重启后仍按 60 秒宽限）。
`TOKENS` / `AUTH_FAILS`：提交频控、登录失败计数。**重启即清空**，这是有意的（不留垃圾）。

---

## 二、`data/*.json`

### `economy.json`（农场配置）

`farm` 块包含 `Mode`、`Plots`、`Crops`、`Steal` 和 `LogMax`；作物包含名称、图标、成本、售价、生长秒数和独占秒数；偷菜配置包含比例、每日次数和名义积分上限。服务启动时读取；配置不可用时农场写入关闭，注册玩家仍可只读查看冻结本金。配置由 `validate.py` 检查，具体字段及约束见 `docs/FARM-PLAN.md` 第 4 节。

### `questions.json`（18 题）

```json
{"id":"q1","lane":"main","q":"题干","options":[{"text":"选项","dims":["worker"]}, ...]}
```

- `lane` 目前只有 `"main"`（单轴）。改成多轴要同步改 `validate.py` 的 `LANES`。
- 每题**必须 4 个选项**，选项里的 `dims` 必须指向 `personalities.json` 里存在的 `id`，且同题内不许重复（`validate.py` 会拦）。
- 最后一个选项的 `dims[0]` 用作平票兜底。

### `personalities.json`（8 张群友特征卡）

```json
{"id":"worker","lane":"main","kind":"signature","name":"苦逼上班族",
 "subtitle":"...","badge":"ON DUTY","flair":"...","color":"#378ADD",
 "note":"...","claim":"...","fallback":"..."}
```

必填全字段（`validate.py` 检查）：`name` `subtitle` `badge` `flair` `color` `note` `claim` `fallback`。
`kind`：`signature`（签名卡，单轴下全部是这种）/ `crowd`（群像卡，需要 `crowd` 字段）。
8 个 id：`worker` `repeater` `gamer` `maker` `teacher` `tech` `qmark` `passer`。

> **`id` 只描述特征，不写真实人名。** 结果页只出卡片，认领角色在留言板的「角色认领」里。这是用户拍板的边界。

### `trivia.json`（群史认证彩蛋 26 题）

```json
{"id":"t1","q":"题干","options":["A","B","C","D"],"answer":1,"note":"实录出处说明"}
```

`answer` 是**下标从 0 开始**。前端静态 `fetch` 这个文件并本地判分，所以答案对前端可见 —— 这是彩蛋不是考试，可以接受。

### `stickers.json`（151 张表情包元数据）

```json
{"id":"01","file":"stickers/01.webp","src":"说了一堆小璃话.png","label":"发完自己也愣了一下",
 "alias":"说了一堆小璃话","scene":"...","series":"","fmt":"png","w":480,"h":480,
 "animated":false,"bytes":42538,"rarity":"SSR","type":"echo"}
```

| 字段 | 作用 |
|---|---|
| `id` | `"01"`~`"152"`，**图鉴和抽卡的唯一键**，共 151 张（**40 已下架**：2026-11-06 与 47 重复，文件与配置三处同删）。原声组 + 头像组 `type=muse`：39-49（第一弹）、50-76（第二弹）、77-105（卡池3，2026-11-14）、**106-152（卡池4 / `gacha.json` 的 `up4`，2026-11-17）** |
| `file` | 网页实际加载的 webp 路径 |
| `src` | **原始表情包文件名（人肉手写的私货）** —— 服务端 `/api/stickers` 下发前剥除，静态直读也已封死。加新卡时可以继续填 |
| `rarity` | `N` / `R` / `SR` / `SSR`；抽卡概率不在本文件，在 `data/gacha.json` 各池 `rates`（import 期读一次，改配置要重启） |
| `label` `alias` `scene` | 图鉴里展示的文案 |

> ⚠️ **两套 ID 空间别混**：表情包是 `"01"`–`"152"`，小测卡是 `worker`/`night`… 校验图鉴要用 `STICKER_IDS`，不是 `VALID_CARDS`。踩过。

### `gacha.json`（抽卡配置，2026-11-06 起配置驱动）

```json
{"default_pool":"base",
 "pools":{"base":{"label":"群友原声","rates":{"SSR":0.05,"SR":0.18,"R":0.32,"N":0.45},
                  "cost":{"1":20,"10":180},"dupe_refund":{"N":2,"R":5,"SR":10,"SSR":20},
                  "source":"stickers","cards":{"SSR":["01","09","26","30"]}}}}
```

| 字段 | 作用 |
|---|---|
| `default_pool` | 默认池名（`"base"`） |
| `pools.<名>.label` | 池显示名；抽卡页池按钮与预览条按 `pools` 顺序配置驱动，加池前端零改动 |
| `rates` | 各稀有度概率（base：SSR 5%/SR 18%/R 32%/N 45%；up1–up4：SSR 10%/SR 20%/R 32%/N 38%）；**顺序即累加序，最后一段兜底**，原样下发前端不做归一化 |
| `cost` | 单抽/十连价（`{"1":20,"10":180}`，各池一致） |
| `dupe_refund` | 重复卡返分（N 2 / R 5 / SR 10 / SSR 20） |
| `source` | 可选卡源标记（base = `stickers` 全图鉴按稀有度抽） |
| `cards` | 按稀有度**显式锁卡**：base SSR 锁 4 张老 SSR（拍板口 12，UP 头像组不回流常驻）、up1 锁 39/41-49、up2 锁 50-76、up3 锁 77-105 的 19 张（SSR 11 + SR 8）、up4 锁卡池4 的 106-152 全部 47 张（N/SR/R/SSR 分档）；缺省回落全图鉴 |

现 5 池：`base`（群友原声）/ `up1`（头像第一弹）/ `up2`（头像第二弹）/ `up3`（头像第三弹）/ `up4`（头像第四弹，2026-11-17）。SSR 200 抽天井跨池共享（`st.gacha_pity`，`app.py::GACHA_SSR_CEILING`）。**加池 = 配置加一节，代码零改动；本文件 import 期读一次，改完必须重启**（注意本文件是 CRLF 行尾，`stickers.json` 是 LF，写回按各自行尾否则整文件假 diff）。

### `spy_words.json` / `draw_words.json`

- `spy_words.json`：129 组词对 `["可乐","雪碧"]`（I-19 扩的 30→129），`[0]` 平民词、`[1]` 卧底词。
- `draw_words.json`：200 个词，纯字符串数组。
- 两者**每次开局重读文件**，改完立刻生效，不用重启。

### `admins.json`（管理员白名单，I-34 公告批）

```json
{"note":"谁拍板、边界说明（人读的）","pids":["<pass_id>", "..."]}
```

- `pids`：通行证 pass_id 白名单——**只有名单内的人能发官方公告**（`kind=notice`，`/api/message` 服务端校验）；bug 汇报（`kind=bug`）所有群友都能发。当前 = 琉小凜一个账号（线上号 + 本地开发副本号各一条，见 `note`）。
- `note`：人读的说明（拍板出处、两个 pid 的来历）。
- **不在 `STATIC_DATA` 白名单**，静态服务不下发；也**别把 pid 抄进文档**（pass_id 是半敏感凭证的一半）。

### `rogue_*.json`（肉鸽牌局内容表，2026-11-14 起）

| 文件 | 内容 |
|---|---|
| `rogue_jokers.json` | **150 张小丑**（Common 61 / Uncommon 64 / Rare 20 / Legendary 5；id/sticker/cost/rarity + 效果词表 trigger/ops/growth/target/chance/mod/…）。**J1（2026-11-17）**：`meta.rarityWeights` 抽取权重（默认 `{common:70,uncommon:25,rare:5,legendary:0}`；0=不可随机出，传奇只从 The Soul 指定生成），每张可选 `weight`（卡级权重，缺省 1）。**J2 落地（2026-11-17）**：追加 66 行（3/42/16/5），数值逐字照 balatrowiki（145 张普通/罕见/稀有 + 5 张传奇），贴纸用旧闲置 20 + 卡池4 46 张（留 `01`）；可选字段 `xmult/xmult_if/xmult_empty/xmult_per_rarity/xmult_target/xmult_cycle/xmult_decay/per_blind_xmult/sell_sum_mult/strip_enh/convert_played/card_growth/play_once/retrigger.expire_hands/discard_hook/blind_start/death_save/allow_dupes/free_planets/debt_limit/boss_mute/copy/shop_exit_negative/on_sell/round_end_make/round_end_money/boss_kill_money/jokers_sell_value/mod_decay/extra_interest/obelisk`；词表与 66 卡映射见 `docs/ROGUE-PLAN.md` J1/J2，旧数据缺字段零影响 |
| `rogue_bosses.json` | **29 个 Boss 词条 = 24 普通 + 5 终局**（B8，Balatro 全量；v4 新增 `the_hydra`「三头蛇」多阶段词条：effect=phases、param.n=3、min_ante=9 只进无尽普通池——总血量=blindReq 均分 n 段、每手最多打 1 段溢出不结转、战前可 `POST /api/rogue/bossphase` 放弃分段；`showdown/min_ante/reward` 见 `docs/ROGUE-PLAN.md` B8） |
| `rogue_tags.json` | 24 个标签（T2：Balatro 全量；effect 词表 + `min_ante`/`weight` 抽取字段，见 `rogue_core.py`「标签」段） |
| `rogue_enhancements.json` | 增强 8 / 版本 4 / 蜡封 4 |
| `rogue_consumables.json` | 星球 9 / 塔罗 22 / 幻灵 19（Balatro 18 + 本站静音键；S2 起幻灵行可带 `weight`（Spectral 包内容权重）与 `requires`（池依赖，The Soul 依赖传奇小丑）） |
| `rogue_decks.json` | 开局牌组 16 行 = normal + Balatro 15 套（D2；`param` 数值键 + `start_vouchers/start_consumables/start_tags/boss_tag/build/no_interest/round_end_*_money/plasma/shop_spectral/blind_scale` 可选字段，见 `docs/ROGUE-PLAN.md` D2b） |
| `rogue_vouchers.json` | Voucher 信物 32 张（16 对基础+升级；effect 词表见 `rogue_core.py`「Voucher」段，休眠卡不上架） |
| `rogue_stakes.json` | 赌注难度 8 档（White..Gold 累积式：选第 N 档 = num≤N 全部修饰符生效；effect=stake_mods，param 词表见 `rogue_core.py`「Stake 赌注难度」段；会话增量 `stakeDefs/stakeId/shopStickers`，slot 增量 `stk/pr`） |
| `rogue_packs.json` | 补充包 15 包 = 5 类 × 3 尺寸（cost/size/choose/kind/weight/family/icon/first_run；字段词表见 `rogue_core.py`「Pack 补充包」段；会话增量 `pdefs/shopPacks`，shop 增量 `packs/pendingPackChoose`） |
| `rogue_challenges.json` | 挑战 21 行 = Balatro 20 + 本站 long_night（C1/C2：deck/stake/start/rules/goal 字段词表见 `rogue_core.py`「Challenge 挑战牌组」段；C2 新规则键 `no_hand_money/no_shop_jokers/all_jokers_eternal/debuff_played/chips_cap_money/card_enh/card_seal/card_enh_face/hand_size_base/hand_size_money_*/discard_cost/price_step/face_down_chance/joker_lock_ante/ban_bosses/ban_tags/ban_packs/ban_consumables`；**RW（2026-11-18）每行加 `reward_pts`**（首通积分 60/100/150 三档，分档理由见 meta.reward；会话快照透传，掉落稀有度难度按 60=1/100=2/150=3 折算）；**v4（2026-11-19）每行加 `tier`**（normal/bronze/silver/gold/rainbow 五档 = 3/6/5/6/1，色标与全清成就、重复津贴档位都按它；新规则键 `deck_ranks {remove,dup}` 牌堆按点数改造、`start.jokers[].pinned` 钉死最左槽；空壳挑战机制已补齐——刀尖上 pinned 匕首/巨石双永恒小丑/十五分钟城市+疯狂世界 deck_ranks/美杜莎大理石小丑）；会话增量 `chDefs/challengeId`，state 增量 `challenge/chWon`） |
| `rogue_cc.json` | 危机合约 CC：**debuffs 26 行 + buffs 22 行**（CC1 11+9；CC2 +14+12；**CC3（2026-11-18）一次性词条替换**：盲注加码/启动资金/开包多选/跳关津贴/消耗品回扣，空架改「本局无补充包」+4、整架重排 cost4，见 `docs/ROGUE-PLAN.md` §8.2.3c；字段 `id/name/desc/icon/axis/category/points|cost/effect/param`，effect 词表全文见 `rogue_core.py`「危机合约 CC」段；`meta.limits` 数量上限 3/2；点数经济与冲突规则见文件 meta）。会话增量 `ccDefs/ccDebuffs/ccBuffs/ccRisk/ccSpecialty/ccRerollFree/ccLovePaid` + **CC2 运行时字段** `ccFirstPlayed/ccPackHalfUsed/ccSkipPaid/ccUsePaid/ccLastType`（全走 .get 兜底，旧会话零漂移），state 增量 `cc`（`{risk,debuffs,buffs,specialty,left}`，没打合约 = None） |
| `rogue_items.json` | 道具系统 IT：items 5 行（字段 `id/name/desc/icon/rarity/price/effect/param/droppable`；effect 词表全文 `mod/sell_bonus/reroll_free/start_joker` 见 `rogue_core.py`「道具 ITEM」段；`meta.cap=9` 每种库存上限、`meta.drop` 掉落口径：打穿主局 35% / 普通打完 15% / 认输弃局不掉、seed 派生不读系统随机；**RW（2026-11-18）起 rarity 参与 uncommon 占比两级抽取**（25% + difficulty×8% 封顶 65%，难度 0 = 旧等权口径零漂移））。账号库存 `passes.pid.rogue_items`，会话增量 `itemDefs/itemId/itemRerollFree/itemSellPaid`，state 增量 `item/drop`（没带/没掉 = None） |

- 引擎零知识：只认 effect 词表与 param，卡名/描述是给人看的；完整 schema 与数值出处见 `docs/ROGUE-PLAN.md` §5 / 附录 A。
- 都是 **import 期读一次**，改完必须重启；改数值前先跑 `tools/deck_sim.py` / `tools/rogue_math.py` 复验。
- 不在 `STATIC_DATA` 白名单，静态服务不下发。

---

## 三、`资料/`（不进 git，125MB）

```
资料/
├─ 聊天记录导出-2026-11-05/   68MB  21.1 万条群消息 + 分析报告（字段表见该目录 README.md）
├─ 群友表情包/                39MB  38 张原始表情包（stickers.json 的 src 就是这里的文件名）
└─ 截图-2026-11-04/           18MB  13 张 QQ 群截图（做题目时的原始素材）
```

### 用统计数据时的注意事项

- **统计用 `fts_group.jsonl`**（文本最全，2022-12-05 起，21 万行）；要**表情包/图片元素**用 `group_<GROUP_ID>.jsonl`（2024-02-03 起）。
- 主库 2026-01-24 之后整段损坏，那段只有文本、没有表情包元素。**这是已知缺口，不是数据错误。**
- `fts_group.jsonl` 里没有 QQ 号，只有 NT 内部 `uid` —— 用 `uid_map.json` 换算。
- 按 md5 统计表情包**不可靠**：QQ 发送会重编码，桌面手存的图和消息里的 md5 大多对不上。
- 谁是谁：用户本人 = 群里的**琉璃喵**（QQ 1530483582，画师）。
