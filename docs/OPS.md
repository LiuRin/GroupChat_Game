# 管理手册（OPS）

> 2026-11-05 建立。管理员（小凜）日常怎么管这个站：发积分、重置密码、查数据、改口令。
> 原则一句话：**不建 web 管理后台**——功能冻结的规矩 + 网站上少一个攻击面 + 30 天玩具不值得。

> **⚠️ 双实例提醒（2026-11-09）**：服务器上有两个实例——**8787 = 正式服**（systemd `group-quiz`，群友在用），**8788 = 测试服**（`group-quiz-test`，空库）。
> **所有写操作（grant/resetpw/批量发分）动手前必须确认目标是哪台**；用户没说就先问，不许默认 8787。
> 两套的目录、单元名、口令、数据差异见 [SERVER.md](SERVER.md) 第二节；本文下面的命令默认只对**正式服**（`group-quiz` / `/opt/group_quiz`），要动测试服就把这两处一起换掉。
> 另：手动跑 ops.py 要用 `/opt/miniconda3/bin/python`（系统 python3 是 3.8，import app 会因麻将库的 `match` 语法直接炸，2026-11-07 实测）。

## 一、标准操作流程

**账本写操作（grant / resetpw / recheck / honor / farm-refund）仍必须停服**——服务每请求读-改-写 `state.json`，外部同时改会被覆盖，且服务持有 state 独占锁：

```bash
systemctl stop group-quiz            # 1. 停服（必须！运行时改 state.json 会被 save_state 覆盖）
cd /opt/group_quiz
/opt/miniconda3/bin/python ops.py <命令>   # 2. 改数据（必须用 miniconda 的 python，别用系统 python3）
systemctl start group-quiz           # 3. 起服
```

停服几秒钟而已，群友最多看到一次刷新失败。

> **维护开关（maint）例外：2026-11-17 起在线生效、不用停服。** 开关本体在 `data/flags.json`，服务每请求按 mtime 读（≤1 秒生效），`ops.py maint` 直接原子写该文件，不再碰 state、不再抢独占锁：
> ```bash
> cd /opt/group_quiz
> /opt/miniconda3/bin/python ops.py maint mj on "修 bug 中，预计 10 分钟"   # 服务运行中直接执行（默认 entry）
> /opt/miniconda3/bin/python ops.py maint mj off                            # 恢复
> ```
>
> **两档语义**：
> - `on` 默认 **entry**（计划更新用）：只拦「进入 / 开新局」（`new/create/join/start/again/rematch`），**放行进行中局的轮询与操作**；
> - `on --hard`（紧急止血用）：整局全拦，连进行中的轮询/动作一起 503。
>
> **排干式更新（推荐流程）**：开 `entry` → `python3 ops.py active` 看还有哪些局没结束 → 等它们打完 → 传包 + `systemctl restart`（0.5 秒）→ `maint off`。这样玩家不会被半局卡住，旧局也不会跑在新代码上。
>
> 白名单从注册表自动派生（`GAMES ∪ ROOM_GAMES`），新游戏注册即可维护。拦截面 = 注册表游戏的 GET `/api/{game}/state` 与 POST 动作（`app.py` 的 `_maint_check`）；单人玩法（gomokuai/mines/chimp/num/seq/stocks/rogue）/留言板/榜不受影响。
> 迁移：旧 `state.maintenance` 里的 on 项会在服务启动时自动搬进 `flags.json` 并清空 state 侧记录，不需要手工处理；旧条目没有 mode，按 hard 处理。
> **完整操作流程（排干步骤 / 等不到局结束怎么办 / 紧急止血 / 边界）见下面「维护开关与排干式发布」小节。**

> **`honor --live` 已停用**：读回荣誉只证明该字段存在，无法发现工具把服务刚写入的积分等其它字段覆盖成旧值。停服后去掉 `--live` 再执行；旧参数会明确拒绝，退出码 2。荣誉内容与查询方式保持原有规则。

## 二、ops.py 命令

| 命令 | 干什么 | 例 |
|---|---|---|
| `python3 ops.py show <uid\|pid\|名字>` | 查某人积分/图鉴/绑定 | `python3 ops.py show 测试君` |
| `python3 ops.py grant <uid\|pid\|名字> <±分>` | 发积分 / 扣积分 | `python3 ops.py grant xiaolin +100` |
| `python3 ops.py resetpw <uid> <新密码>` | 重置登录密码（同 PBKDF2 方案，≥6 位） | `python3 ops.py resetpw xiaolin newpw123` |
| `python3 ops.py top [N]` | 积分榜前 N | `python3 ops.py top 20` |
| `python3 ops.py maint <game> on [原因] [--hard]` | **维护开关**：把某个注册表游戏标为「维护中」。默认 **entry**（只拦进入/开新局，进行中的局可打完）；`--hard` 整局全拦（紧急止血）。**在线生效，不用停服**（写 `data/flags.json`，服务 ≤1 秒读到） | `python3 ops.py maint mj on "热更窗口"` / `python3 ops.py maint mj on "紧急" --hard` |
| `python3 ops.py maint <game> off` | 恢复该游戏 | `python3 ops.py maint mj off` |
| `python3 ops.py maint list` | 看哪些在维护中（带 entry/hard 标注） | |
| `python3 ops.py farm-refund` | 农场停服退款：持账本独占锁，逐块返还冻结本金并清空地块，重复执行不重复退款 | 先停服并核账，再执行 |
| `python3 ops.py active` | **只读**：列出还没结束的局/会话（房间 + 肉鸽/人机会话），配合 entry 维护「等这局打完再更新」 | `python3 ops.py active` |
| `python3 ops.py scan [N]` | 扫描者/爆破统计：谁在扫、试了什么口令、什么 UA（**只读 access.log，服务运行中随时看，不用停服**） | `python3 ops.py scan 20` |
| `python3 ops.py honor <uid\|pid\|名字> [--color X] [--pre X] [--post X] [--title 文本]` | **荣誉标识**（名字颜色 / 前缀符号 / 后缀符号 / 称号，后台专属，用户侧改不了）。**停服后写入，持有独占锁** | `python3 ops.py honor 小凛 --color violet --pre star --title 站主` |
| `python3 ops.py honor <key> --clear` | 摘掉荣誉标识（可只清某一项：`--color ""` 这类空串；什么都不带给清空全部） | `python3 ops.py honor 小凛 --clear` |
| `python3 ops.py honor --list` | 列出所有带荣誉标识的人（只读，服务运行中随时可跑） | `python3 ops.py honor --list` |

uid / pass id / 展示名三种都能认（resetpw 只吃 uid，因为密码挂在账号上）。
实现上它直接 `import app` 复用 `load_state` / `save_state` / `hash_pw`——数据格式和哈希方案永远跟主程序一致。

### 维护开关与排干式发布（drain，2026-11-17）

维护开关解决的是「要重启又不想打断玩家」：先把游戏的**入口**关掉，让已经开局的人打完，再部署重启，最后放开。两档语义：

| 档位 | 命令 | 拦截范围 | 用在哪 |
|---|---|---|---|
| **entry**（默认） | `maint <game> on [原因]` | 只拦进入/开新局：`new/create/join/start/again/rematch`；放行进行中局的 `GET /api/{game}/state` 与局内动作 | 计划更新：等现有局结束再重启 |
| **hard** | `maint <game> on [原因] --hard` | 整局全拦，连进行中的轮询/动作一起 503 | 紧急止血：出严重 bug、必须立刻停 |

**计划更新标准流程**

1. 开 entry（可以一次开多个游戏）：
   ```bash
   cd /opt/group_quiz
   /opt/miniconda3/bin/python ops.py maint mj on "今晚更新，本局可打完"
   /opt/miniconda3/bin/python ops.py maint ddz on "今晚更新，本局可打完"
   /opt/miniconda3/bin/python ops.py maint liar on "今晚更新，本局可打完"
   ```
2. 看还有哪些局没结束：
   ```bash
   /opt/miniconda3/bin/python ops.py active
   ```
   输出 = 游戏 + 房间号/人数（或肉鸽/人机会话数）。只反映**落盘状态**；在线心跳在内存，不代表人还在页面上。
3. 等这些局打完（房间结束/过期、会话 over 或被 TTL 回收）。期间新玩家进不来，旧玩家可以继续玩。
4. 部署 + 重启：按 [DEPLOY.md](DEPLOY.md) 传包，`systemctl restart`（约 0.5 秒；state 在盘上，旧局刷新后可续）。
5. 关维护：
   ```bash
   /opt/miniconda3/bin/python ops.py maint mj off
   ```
6. 复核：`ops.py maint list` 应回「无维护中的游戏」；再抽一个游戏开局确认 200。

**等不到局结束怎么办**

- 长局（肉鸽几十层）可能等很久：要么继续等，要么 `--hard` 硬清（进行中的局立刻 503，重启后玩家刷新可续，但体验是「被打断」）。
- 直接重启也不会丢数据：0.5 秒窗口内正在提交的动作会失败一次，玩家重试即可。entry 的价值是避免「半局卡住 + 旧局跑新代码」，不是替代等待。

**什么时候不要用 entry**

本次改动涉及**局内规则/结算/会话结构**（改麻将算番、肉鸽计分、房间状态机）时，旧局打完也可能对不上新代码——用 `--hard` 全拦，或挑没人的时间直接发。entry 只适合不影响进行中局语义的改动（加接口、改前端、加数据）。

**紧急止血**

```bash
/opt/miniconda3/bin/python ops.py maint mj on "正在修 bug" --hard
# 修完/重启后
/opt/miniconda3/bin/python ops.py maint mj off
```

**已知边界（别踩）**

- `maint on` 自 2026-11-17 起默认 **entry**；要全拦必须显式 `--hard`。
- 单人玩法也在注册表里：`maint rogue on` 会拦 `rogue/new`（开新局），但放行进行中的出牌（entry）。
- **炒股类（`stocks` / `stocks2`）开 entry 等于没开**：这两个没有「开局」动作，路由只有 `trade`（stocks）与 `order`/`cancel`/`favorite`（stocks2），`ENTRY_ACTIONS` 一个都命中不了，entry 下所有请求照常放行。要拦只能 `--hard`，或挑没人的时间直接发。
- **没有「全站一键维护」开关**；整体停服走 `systemctl stop`，或逐个游戏开 hard。
- `data/flags.json` 写坏/丢失 = 按「无维护」处理（服务不崩），别删它指望拦住玩家。
- `maint list` 会标 `（只拦进入/开新局）` 或 `（全拦）`；配合 `ops.py active` 一起看。

### 荣誉标识（`ops.py honor`，2026-11-15）

给积极测试的群友发的「后台专属皮肤」：名字颜色 + 前缀符号 + 后缀符号 + 称号。**用户侧没有任何入口**（`/api/pass/appearance` 不认这个字段），只有这条命令和直接改 `state.json` 两条路。

- **白名单硬编码**，打错直接拒绝、不静默降级：
  - `--color`：`amber` / `violet` / `mint` / `sky` / `rose`
  - `--pre` / `--post`：`star ✦` / `spark ✧` / `crown ♛` / `fire ⚡` / `flask ⚗` / `heart ♥` / `leaf ❀` / `note ♪` / `gear ⚙` / `flag ⚑`（存令牌，下发才是字符）
  - `--title`：称号，最多 8 字，`<>` 与控制字符自动清掉
- **部分更新**：只给 `--color` 就只换颜色，其余保持；传空串（`--color ""`）清掉该项；`--clear` 清空全部。
- **写入前停服**：`honor` 与 `grant/resetpw/recheck` 共用账本独占锁（**`maint` 2026-11-16 起已在线化，走 `data/flags.json`，不在此列、不用停服**）；`--live` 已在 2026-11-16 停用，改完再起服。
- 完整用法与字段含义见 `docs/DATA.md` 的 `honor` 一节。
- 展示位置：座位 / 大厅、留言与公告、积分榜与各类榜、个人档案与群友档案、通行证弹窗；荣誉颜色优先于铭牌金色，且颜色总与符号/称号同时出现（不单靠颜色表达身份）。
- 典型场景：内测期帮忙试 bug 的群友 → `--color violet --pre star --post crown --title 内测老兵`。

## 二点五、访问记录（access.log）

- **只记没进门的人**：401（扫端口/乱路径/试口令）、303（试对口令换到 cookie 的），每条 JSONL 记时间/IP/方法/路径(含试的 k)/状态/UA。进门的正常流量只在内存计数，不逐条记——群友浏览器每秒轮询，记了全是垃圾。
- 位置：项目根 `access.log`，**不进 git**；超 5MB 自动轮转成 `access.log.1`（只留一代）。
- 看：`python3 ops.py scan`（汇总：Top IP / Top UA / 被探路径 / 最近 N 条，试对过口令的 IP 打 `*` 警示）；或 `tail -f access.log` 实时盯。
- 用途：30 天里谁在爆破一眼可见；若有 IP 打过 `*`（试对口令）说明口令可能泄露，立刻换 `ACCESS_CODE`。
- 注意：记录含试出来的口令明文（进站成功的也记），**这个文件别外传**，跟 state.json 一个待遇。

## 三、日常谁来执行

两条路，效果一样：

1. **叫砚（AI）执行**：通过腾讯云远程命令（TAT）在实例上跑上面的流程，不需要你 SSH。适合"给某某补 50 分"这种一句话的事。
2. **自己 SSH**：`ssh root@106.52.115.47`，跑同样的命令。适合你在手机旁边不方便喊 AI 的时候。

## 四、其他常用操作

| 要干什么 | 怎么做 |
|---|---|
| 换进站口令 | 改 `gq/auth.py` 的 `ACCESS_CODE`（app.py 从它 import，**与 `start.cmd` 两处同步**）→ `systemctl restart group-quiz`。**口令给 16 位以上随机串**。gate 的伪装策略：无 cookie 时全站统一 nginx 风格 401（没有输口令的页面，进站只能靠带 `?k=` 的链接）；再加防爆破限流——同 IP 10 分钟内错 30 次后 `?k=` 被整体无视，错误响应与"没带口令"逐字节一致（2026-11-05 增，隔离实例实测） |
| 看服务日志 | `journalctl -u group-quiz -n 100`（服务本身不记请求日志，只看崩溃/启动） |
| 手动备份 | 停服后同时备份 `state.json` + `plays.db`，见下方「备份与恢复」 |
| 恢复备份 | 停服 → 按下方「备份与恢复」放回两件 → 验证 → 起服 |
| 改题库/贴纸/角色卡/卡池 | 见 `docs/RULES.md` 第 2 节：`questions/personalities/stickers/gacha` 支持热加载，只许尾部追加/改文案，≤1 秒生效；删改 id 会被拒绝并提示重启。卧底/画猜词库照旧热替换 |
| 下架 | 见 `docs/DEPLOY.md` 第八节 |
| 某个多人游戏出 bug，先别让玩家玩 | `python3 ops.py maint mj on "修 bug 中"` ——**服务运行中直接执行**，≤1 秒生效；修完 `maint mj off` 立即恢复。详见上方 maint 说明 |

### 备份与恢复（state.json + plays.db）

`state.json` 管账号/积分/图鉴/留言/房间，`plays.db` 管对局流水/活跃天数/麻将牌谱，两件必须同批备份。`plays.db` 是 WAL 模式，运行时另有 `plays.db-wal` / `plays.db-shm`，不能只 `cp plays.db`。

备份（停服）：

```bash
systemctl stop group-quiz
cd /opt/group_quiz
d=backup/$(date +%F-%H%M)
mkdir -p "$d"
cp state.json "$d/state.json"
/usr/bin/python3 -c "import sqlite3; s=sqlite3.connect('plays.db'); d=sqlite3.connect('$d/plays.db'); s.backup(d); d.close(); s.close()"
systemctl start group-quiz
```

这一行只用到标准库 `sqlite3`，系统 `python3` 3.8 能跑；`ops.py` 仍按上面用 miniconda。

恢复（停服）：

```bash
systemctl stop group-quiz
cd /opt/group_quiz
d=backup/<时间戳>
rm -f plays.db-wal plays.db-shm
cp "$d/state.json" state.json
cp "$d/plays.db" plays.db
/opt/miniconda3/bin/python ops.py show <uid>   # 积分
/opt/miniconda3/bin/python ops.py plays        # 日志总数
/opt/miniconda3/bin/python ops.py hands        # 麻将牌谱
chown www-data:www-data state.json plays.db*   # 验证命令可能以 root 生成 -wal/-shm
systemctl start group-quiz
```

三项都对再起服。恢复的 `plays.db` 是 backup API 生成的单文件快照，恢复前必须清掉旧 `-wal` / `-shm`；若手工备份时连 `plays.db-wal` 一起拷了，恢复就三件一起放回并跳过 `rm -f`。`show` 停服执行，`plays`/`hands` 只读。

## 五、为什么不用更"正规"的方案（决策记录）

- **web 管理页**：要加管理员鉴权、新接口、新前端 = 违背功能冻结，且多一个可被扫到的攻击面。不做。
- **直接 SQL/手工改 JSON**：state.json 格式有 `normalize` 兜底但手改容易漏字段；ops.py 走主程序同一套读写函数，零漂移。
- **在线热改**：服务每请求读-改-写 state.json，外部同时改必被覆盖。所以账本（积分/账号/荣誉）仍是"停服 → 改 → 起服"唯一正确姿势。**例外是维护开关**：它从 2026-11-17 起放在独立的 `data/flags.json`（只读下发、不参与账本），因此可以在线改、≤1 秒生效。

## 六、月底下架前的活动数据统计

> 服务器 **2026-12-04 17:19 到期释放**。先按 DEPLOY 第七节把 `state.json` + `plays.db` 拉回本机，再统计——**报表只对从服务器拉回来的那份有意义**。

| 想知道 | 看哪 |
|---|---|
| 谁玩了多少局、玩什么、哪天最活跃、胜场 | `plays.db` 的 `plays` 表（`ts / game / pid / name / result / score / extra`） |
| 谁有多少积分、多少图鉴、留言多少 | `state.json`（`passes` / `users` / `messages`） |

### 一条命令出报表（`tools/monthly_report.py`，只读）

```bash
# 本机，项目根执行（读根目录的 state.json + plays.db）
python tools/monthly_report.py --top 30 --csv _backup/report-202612

# 服务器上直接跑（默认路径就是 /opt/group_quiz 下那两个，root 可读）
/opt/miniconda3/bin/python /opt/group_quiz/tools/monthly_report.py --csv /tmp/report
```

出六块：**总览**（总局数/参与人数/覆盖天数/人均）、**按游戏**（局数/人数/胜场/最近一局）、**玩家榜**、**每日活跃**、**积分榜**（含图鉴数与留言数）、**CSV 导出**（utf-8-sig，Excel 直接打开不乱码）。`--since/--until` 可限定日期区间。

### 口径（三个约定，不认就会算错）

1. **一个人 = 一个 `pid`**（通行证 id），不是 `name`——展示名能改，不能当主键。
2. **注册 vs 游客**：`users` 里某条的 `pass` 指向该 pid = 注册用户；其余是游客通行证。游客同样会进对局流水，统计时自己决定算不算。
3. **胜场**只认 `result` 取值为 `win` / `hit` / `rank1`（各游戏 `log_play` 的约定），其余结果不进胜场列。

### 两个坑

- **AI 代打/补位会把人数算虚高**：麻将断线代打（`mj_ai`）写的是 `AI·xxx`，早期埋点还可能没写 pid（玩家榜显示「无pid」）。要真人数据加 `--exclude-bots`，它剔掉「没 pid」和「名字以 `AI·` 开头」的记录。
- **本机根目录那份 `plays.db` 是开发测试垃圾**：里面混着测试账号、P1、机器人（2026-11-13 实测 1774 条里剔掉 647 条），只适合验证脚本能不能跑，**别拿去汇报**。

要自定义维度，直接改脚本里的 SQL——连接是 `PRAGMA query_only=1` 的只读连接，怎么查都不会写坏线上库。

`access.log` 里还有一份「谁试过口令/扫过端口」的记录，属于安全日志，统计活动数据用不到，别混进给群友看的报表里（它含试出来的口令明文）。

