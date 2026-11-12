# 管理手册（OPS）

> 2026-11-05 建立。管理员（小凜）日常怎么管这个站：发积分、重置密码、查数据、改口令。
> 原则一句话：**不建 web 管理后台**——功能冻结的规矩 + 网站上少一个攻击面 + 30 天玩具不值得。

> **⚠️ 双实例提醒（2026-11-09）**：服务器上有两个实例——**8787 = 正式服**（systemd `group-quiz`，群友在用），**8788 = 测试服**（`group-quiz-test`，空库）。
> **所有写操作（grant/resetpw/批量发分）动手前必须确认目标是哪台**；用户没说就先问，不许默认 8787。
> 两套的目录、单元名、口令、数据差异见 [SERVER.md](SERVER.md) 第二节；本文下面的命令默认只对**正式服**（`group-quiz` / `/opt/group_quiz`），要动测试服就把这两处一起换掉。
> 另：手动跑 ops.py 要用 `/opt/miniconda3/bin/python`（系统 python3 是 3.8，import app 会因麻将库的 `match` 语法直接炸，2026-11-07 实测）。

## 一、标准操作流程（所有写操作通用）

```bash
systemctl stop group-quiz            # 1. 停服（必须！运行时改 state.json 会被 save_state 覆盖）
cd /opt/group_quiz
/opt/miniconda3/bin/python ops.py <命令>   # 2. 改数据（必须用 miniconda 的 python，别用系统 python3）
systemctl start group-quiz           # 3. 起服
```

停服几秒钟而已，群友最多看到一次刷新失败。

> **例外：维护开关（maint）不用停服**。它每次 API 调用实时读盘检查，ops.py 改完立即生效。服务器运行中直接跑：
> ```bash
> python3 ops.py maint mj on "修 bug 中，预计 10 分钟"   # mj 立刻 503
> python3 ops.py maint mj off                            # mj 恢复
> ```
> 拦截面：注册表游戏的 GET `/api/{game}/state` 与 POST 动作都过 `_maint_check`（app.py 两处）。能对谁开由 ops.py 的硬编码白名单决定（`cmd_maint`：gomoku spy draw duel ddz mj）；`gq/registry.py` 的 ROOM_GAMES 实际是 spy/draw/duel/ddz/mj/lianli/liar 七个——lianli/liar 要拦得先把 ops.py 那行白名单补上；gomoku 虽不在 ROOM_GAMES（room_game=False）但在 ops.py 白名单里，`maint gomoku on` 照样拦它。单人玩法（gomokuai/mines/chimp/num/seq/stocks）/留言板/榜不受影响。

## 二、ops.py 命令

| 命令 | 干什么 | 例 |
|---|---|---|
| `python3 ops.py show <uid\|pid\|名字>` | 查某人积分/图鉴/绑定 | `python3 ops.py show 测试君` |
| `python3 ops.py grant <uid\|pid\|名字> <±分>` | 发积分 / 扣积分 | `python3 ops.py grant xiaolin +100` |
| `python3 ops.py resetpw <uid> <新密码>` | 重置登录密码（同 PBKDF2 方案，≥6 位） | `python3 ops.py resetpw xiaolin newpw123` |
| `python3 ops.py top [N]` | 积分榜前 N | `python3 ops.py top 20` |
| `python3 ops.py maint <game> on [原因]` | **维护开关**：把某个多人游戏标为「维护中」，API 全部 503，前端显示原因。**不停服、其他游戏照常**（每次调用实时读盘） | `python3 ops.py maint mj on "修 bug 中，预计 10 分钟"` |
| `python3 ops.py maint <game> off` | 恢复该游戏 | `python3 ops.py maint mj off` |
| `python3 ops.py maint list` | 看哪些在维护中 | |
| `python3 ops.py scan [N]` | 扫描者/爆破统计：谁在扫、试了什么口令、什么 UA（**只读 access.log，服务运行中随时看，不用停服**） | `python3 ops.py scan 20` |

uid / pass id / 展示名三种都能认（resetpw 只吃 uid，因为密码挂在账号上）。
实现上它直接 `import app` 复用 `load_state` / `save_state` / `hash_pw`——数据格式和哈希方案永远跟主程序一致。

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
| 改题库/词库 | 见 `docs/RULES.md` 第 2 节（重启生效；卧底/画猜词库可热替换） |
| 下架 | 见 `docs/DEPLOY.md` 第八节 |
| 某个多人游戏出 bug，先别让玩家玩 | `python3 ops.py maint mj on "修 bug 中"` ——**不用停服**，修完 `maint mj off` 恢复。详见上方 maint 说明 |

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
- **在线热改**：服务每请求读-改-写 state.json，外部同时改必被覆盖。所以"停服 → 改 → 起服"是唯一正确姿势。
