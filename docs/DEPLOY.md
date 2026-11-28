# 部署清单（腾讯云 Lighthouse · 落地版）

> 2026-11-05 定稿。目标实例已确认：**广州 `<CLOUD_INSTANCE_ID>`（Ubuntu-fqqI）**，2C2G / 50G SSD / 4Mbps，公网 `<SERVER_IP>`，**2026-12-04 包月到期**——玩 30 天，到期不续费自动释放。
> 机器档案（目录布局、两套实例对照、端口矩阵、容量增长、换机 checklist）在 [SERVER.md](SERVER.md)，本文只讲「怎么把代码弄上去」。

## 〇、已拍板的决策（别再反复讨论）

| 决策 | 内容 | 拍板时间 |
|---|---|---|
| 无域名 | 不备案、不买证书、不上 nginx | 2026-11-05 用户拍板 |
| HTTP 裸连 | 注册/登录密码明文过公网，已知并接受；出问题兜底 = 积分补偿 | 2026-11-05 用户拍板 |
| 30 天下架 | 2026-12-04 实例到期释放，`state.json` + `plays.db` 提前拉回本机 | 2026-11-05 用户拍板 |

明文 HTTP 的已知边界（详见第八节）：传输无加密、无 DDoS 防护，4Mbps 被打满等于临时下线。

## 一、上线前必配的两件事

| # | 做什么 | 在哪 | 不改的后果 |
|---|---|---|---|
| 1 | **配置密钥真值**——`ACCESS_CODE` 给 16 位以上随机串，别和任何公开过的字符串相同；`SECRET` 随机串配一次后不动（改它 = 全部通行证失效，积分/图鉴/绑定全断） | 部署机建 `gq/secrets_local.py`（模板 `gq/secrets_local.example.py`，已 gitignore），或 systemd 单元 `Environment=GQ_SECRET=… GQ_ACCESS_CODE=…`。**仓库里永远只有占位符，别把真值写回 `gq/auth.py`** | 回退到占位符 CHANGE_ME：gate 自洽但等于没有门，陌生人直接进站。**和 HTTP/HTTPS 无关，照样必须配真值**。gate 自带防爆破：同 IP 10 分钟内错 30 次后 `?k=` 被整体无视，且错误响应与"没带口令"逐字节一致，枚举者看不出这是个口（2026-11-05 增，隔离实例实测） |
| 2 | 确认静态白名单没被放开 | `app.py` 的 `static_allowed`（`STATIC_EXACT/DIRS/DATA` 三组） | `state.json` / `app.py` 可被直读 = P0 泄露 |

**`state.json` 不上传。** `load_state` 在文件缺失时自建空状态（`app.py:286-287`），全新开服最干净——本地测试账号、测试房间零残留。早期文档里"清 rooms 保留 passes/users"是针对带数据上线的场景，全新开服不需要。

配好真值后跑自检：

```bash
python -m py_compile app.py validate.py && python validate.py
```

## 二、打包上传

**只传能跑起来的东西，文档一律不上服务器**（2026-11-13 用户拍板：「文档类的你不用弄到服务器，只需要最小能运行的文件就够了」）：

```bash
# 本机 Git Bash，项目根执行
tar czf gq.tgz --exclude='data/flags.json' --exclude='gq/secrets_local.py' app.py ops.py index.html validate.py regress.py regress_baseline.json \
  gq/ mahjong/ js/ data/ stickers/ vendor/ tests/ tools/
```

| 进包 | 为什么不进包 |
|---|---|
| `app.py` `ops.py` `index.html` `validate.py` `regress.py` `regress_baseline.json` | `docs/`、`README.md`、`PROJECT-BRIEF.md`、`AGENTS.md`（服务器上没人读，`PROJECT-BRIEF.md` 还含口令历史） |
| `gq/`（服务端模块包）、`mahjong/`（麻将算役库）、`js/`（前端模块） | `资料/`（125MB 原始素材） |
| `data/` `stickers/` `vendor/` | `state.json` `plays.db`（线上数据，绝不覆盖服务器）；`gq/secrets_local.py`（密钥真值只在部署机本机，丢了这个文件服务会回退占位符门） |
| `tests/`（几十 KB）：服务器侧唯一的验证手段，DEPLOY 五·补的 rapfi 冒烟就靠它 | `_backup/` `.workbuddy/` `.git/` `__pycache__/` `*.log` |
| `tools/`：重建 rapfi 兼容层用 | |

### 传到服务器：scp 常被挡，走中转

本机与服务器之间**没有稳定的 scp 通道**（TAT 网关会拦长命令与含 URL 的组合；scp 要交互式密码）。实际做法是三段：

```bash
# 1) 本机：加密压缩（包里已无口令——gq/secrets_local.py 被排除；加密防的是中转站窥探代码与数据结构）
tar czf gq.tgz <上面那份清单>
openssl enc -aes-256-cbc -pbkdf2 -in gq.tgz -out gq.tgz.enc -pass pass:<临时口令>

# 2) 本机：把 gq.tgz.enc 传到能公网下载的地方（分享链接 / 对象存储），拿到 URL

# 3) 服务器：下载 → 解密 → 校验 → 解包
cd /opt && curl -fsSL '<URL>' -o gq.tgz.enc
openssl enc -d -aes-256-cbc -pbkdf2 -in gq.tgz.enc -out gq.tgz -pass pass:<临时口令>
md5sum gq.tgz        # 与本机一致再往下走，不一致重传，别带着半个包解压
```

加密口令每次临时起一个，用完就废；不要写成固定值塞进脚本。

**服务器依赖：只有一个 Python 3.10+ 解释器**（没有 pip install、没有 venv、没有 nginx/Docker）。系统自带的 `/usr/bin/python3` 是 **3.8.10，跑不起来**——`mahjong/` 算役库用了 `match` 语法。现网用的是 `/opt/miniconda3/bin/python`（3.14.9），见第五节。

## 三、服务器侧

```bash
mkdir -p /opt/group_quiz
tar xzf /opt/gq.tgz --exclude='data/flags.json' -C /opt/group_quiz
cd /opt/group_quiz && /opt/miniconda3/bin/python -m py_compile app.py && /opt/miniconda3/bin/python validate.py
# 先前台试跑，确认能起（python3 不行，见第二节末尾）
HOST=0.0.0.0 PORT=8787 /opt/miniconda3/bin/python app.py
```

浏览器开 `http://<SERVER_IP>:8787/?k=<你的口令>` 确认能进（此时需先完成第四节防火墙放行）。

`data/flags.json` 是服务器运行时维护开关，不随部署包覆盖；手工解包也必须排除它。回滚先停服并备份当前账本，核对农场冻结本金并退款，再对照旧包移除新增模块；不能直接把部署前账本覆盖当前账本。

**覆盖式部署的两个坑**（都真实踩过）：

1. **`tar xzf` 只覆盖不删除。** 从仓库里移除的目录不会从服务器消失——2026-11-12 炒股2 拆出 main 后，`/opt/group_quiz/stockserver/` 还留在服务器上。部署后比对一次文件清单：

   ```bash
   # 本机
   (cd /d/project/4python/group_quiz && git ls-files | sort) > /tmp/local.txt
   # 服务器（排除运行时数据 + 部署侧产物 compat/、run-rapfi.sh，它们本来就不在 git）
   (cd /opt/group_quiz && find . -type f -not -path './backup/*' -not -path './vendor/rapfi/compat/*' \
      -not -name 'run-rapfi.sh' -not -name 'state.json*' -not -name 'plays.db*' -not -name 'access.log*' \
      | sed 's|^\./||' | sort) > /tmp/srv.txt
   diff /tmp/local.txt /tmp/srv.txt
   # 读法：只在 local 里的 = 这次按规矩没推的（docs/、*.md 属正常）；
   #       只在 srv 里的 = 仓库里已经没有、服务器还留着的残留，该删。
   ```

2. **改了什么决定要不要重启**：`js/`、`stickers/`、`index.html` 这类静态文件是每次请求读盘，**不重启也生效**（浏览器强刷即可）；`questions.json` / `personalities.json` / `stickers.json` / `gacha.json` 走热加载（≤1 秒，见 RULES 第 2 节）；`app.py`、`gq/`、引擎参数类 `data/*.json`（如 `stocks.json`）、`vendor/rapfi` 的 env 改动必须 `systemctl restart`。拿不准就重启——0.5 秒的事。

> **计划内更新先排干**：如果改的是 `app.py`/`gq/`（需要重启），按 [OPS.md](OPS.md) 的「维护开关与排干式发布」先给受影响游戏开 `entry`、用 `ops.py active` 等现有局结束，再执行本节解包与 restart——避免旧局跑在新代码上。紧急 bug 用 `--hard` 立刻止血。
> **例外**：`stocks` / `stocks2` 没有「开局」动作（只有 `trade` / `order` / `cancel` / `favorite`），`entry` 拦不住任何请求——改炒股必须 `--hard` 或挑无人时段直接发，详见 [OPS.md](OPS.md) 的「已知边界」。

## 四、防火墙（腾讯云控制台操作，不是服务器命令）

控制台 → 轻量应用服务器 → 该实例 → **防火墙**（Lighthouse 的叫法，不叫安全组）→ 添加规则：

- 应用类型：自定义，协议 `TCP`，端口 `8787`，来源 `0.0.0.0/0`
- **测试服再加一条 `8788`**（同一台机器第二套，见五·附二）
- 22 端口（SSH）默认已有，别删

现状与「为什么不是安全组」见 [SERVER.md](SERVER.md) 第六节。

## 五、systemd 常驻

`/etc/systemd/system/group-quiz.service`（**下面是 2026-11-13 从服务器 `systemctl cat` 抄回来的实际配置**，不是理想模板）：

```ini
[Unit]
Description=group-quiz
After=network.target

[Service]
User=www-data
WorkingDirectory=/opt/group_quiz
Environment=HOST=0.0.0.0
Environment=PORT=8787
Environment=GQ_RAPFI_BIN=/opt/group_quiz/vendor/rapfi/run-rapfi.sh
ExecStart=/opt/miniconda3/bin/python /opt/group_quiz/app.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
```

**`ExecStart` 用的是 miniconda 的 python，不是 `/usr/bin/python3`。** 系统 3.8 起不来 `app.py`（麻将库 `match` 语法），这条换机时最容易栽——`systemctl status` 会显示 `status=1/FAILURE` + journal 里 `SyntaxError: invalid syntax`。

**权限这步不能省**：目录和文件是 root 建的，`www-data` 写不了 `state.json` = 积分/账号全落不了盘：

```bash
chown -R www-data:www-data /opt/group_quiz
systemctl daemon-reload && systemctl enable --now group-quiz
journalctl -u group-quiz -f        # 看日志确认起来了，Ctrl+C 退出
```

## 五·补、rapfi 兼容运行时（部署机 glibc < 2.34 必做）

仓库自带的 `vendor/rapfi/pbrain-rapfi-linux-clang-avx2` 是在新发行版上编译的，要 `GLIBC_2.32~2.34` / `GLIBCXX_3.4.29-30` / `CXXABI_1.3.13`。**Ubuntu 20.04 是 glibc 2.31，直接跑会 `version not found`。** 这时 `gq/games/gomoku_ai.py` 不会抛错，而是**静默退回随机落子** —— D3-D5 号称「高手/必胜级」，实际乱下，押注 ×5/×25 可被群友稳赚。所以这步是经济安全，不是优化。

判据一条：服务器上 `ldd --version`，**≥ 2.34 可跳过本节**直接跑仓库自带二进制；低于（20.04 = 2.31）才往下做。

做法（不动系统 glibc，独立运行时）：

```bash
sh tools/build_rapfi_compat.sh /opt/group_quiz/vendor/rapfi
```

脚本从镜像取 jammy 的 `libc6 2.35` + `libstdc++6 12` + `libgcc-s1 12`，解出 8 个文件放 `vendor/rapfi/compat/`，生成 `run-rapfi.sh`，最后自动 `START 15` 自检（回 `OK` 才算成）。

手工验协议（不跑脚本、单验引擎活不活）：`cd vendor/rapfi && echo 'START 15' | ./run-rapfi.sh`，秒回 `OK` 才算过；卡住不动、报 `GLIBC* not found` 或 `std::system_error` = 兼容层没配好，别上线。引擎细节与协议坑（USI 交互、权重加载、超时参数）见 `docs/GOMOKU-AI.md`。

**这两个产物不进 git**（`.gitignore` 已挡，约 5.5MB 第三方二进制）：换机/重建时重跑脚本即可。手工搬也可以，但必须以脚本产物为准 —— 尤其 `libgcc_s.so.1` 必须是 gcc-12 那份，沿用系统 gcc-10 版会 C++ 运行时混版，引擎抛 `std::system_error: Invalid argument` 直接崩。

然后让服务用它，单元里加一行（`group-quiz` 与 `group-quiz-test` 都要）：

```ini
Environment=GQ_RAPFI_BIN=/opt/group_quiz/vendor/rapfi/run-rapfi.sh
```

```bash
systemctl daemon-reload && systemctl restart group-quiz
```

验证（两处都对才算完）：进程环境里有这个变量，`tr '\0' '\n' < /proc/$(pgrep -f group_quiz/app.py | head -1)/environ | grep GQ_RAPFI`；以及 rapfi 冒烟真走出合法落子 —— 只 `systemctl status` 看着 active 不算数，引擎起不来服务照样 active。

```bash
cd /opt/group_quiz
GQ_RAPFI_BIN=/opt/group_quiz/vendor/rapfi/run-rapfi.sh \
  /opt/miniconda3/bin/python tests/gomokuai_tests.py     # 期望 29 checks, 0 FAIL
```

**手动跑测试时那个 `GQ_RAPFI_BIN=` 前缀不能省**（2026-11-13 实测）：测试进程不在 systemd 环境里，不传就走默认二进制路径，`rapfi D3 一手合法落子` 那条会 FAIL（返回 None），其余 28 条照样绿——看着像引擎坏了，其实是没告诉它走兼容层。

**服务器升级到 glibc ≥ 2.34（如换 22.04）后**：删 `compat/` 与 `run-rapfi.sh`、去掉这行 env，直接跑仓库二进制。

## 五·附二、测试服（8788）

> **2026-11-18 测试服已下线**：`/opt/group_quiz_test`、systemd 单元 `group-quiz-test`、防火墙 8788 规则、以及散落在 `/opt` 的 `gq_test_*` 旧备份全部删除（删前 state.json 已 4 天半没写过）。唯一留底 `root@/opt/gq_test_final_20261118.tgz`（18M，含代码 + state + plays）。
>
> 本节保留作**恢复步骤参考**：解归档回 `/opt/group_quiz_test` → 按下面三条配好 → 加回 8788 防火墙 → `systemctl enable --now`。
>
> ⚠️ 注意 `tools/deploy.sh` **不带 `--prod` 时默认目标就是这套测试服**。测试服没了以后，裸跑会因「目标目录不存在」直接 die——这是安全的（不会误伤正式服），但正式部署必须显式 `--prod`。

2026-11-09 起同一台机器上跑第二套，用于试新功能与验证部署流程，**数据与正式服完全隔离**（空库起步）。两套的对照表见 [SERVER.md](SERVER.md) 第二节，这里只列部署时**必须做对的三件事**：

1. **目录 / 端口 / 单元名全换**：`/opt/group_quiz_test`、`PORT=8788`、`group-quiz-test.service`。
2. **`gq/secrets_local.py` 不能丢**。开源脱敏后仓库/包里只有占位符，各实例的真值在部署机本机的 `gq/secrets_local.py`。tar 覆盖不删除、包里也不含它，正常部署原地保留；只有手工删目录重解包才会丢——丢了按 `gq/secrets_local.example.py` 重配：

   ```bash
   ls /opt/group_quiz_test/gq/secrets_local.py   # 在就行
   tar xzf /opt/gq.tgz --exclude='data/flags.json' -C /opt/group_quiz_test
   ```

3. **单元里的 `GQ_RAPFI_BIN` 指向 test 目录**（`/opt/group_quiz_test/vendor/rapfi/run-rapfi.sh`）。直接照抄正式服那行不会报错，但两套指着同一份二进制——将来删正式服目录，测试服的 AI 会跟着瘫。

验证与冒烟同第六节，端口换成 8788、口令用测试服 `gq/secrets_local.py` 里那套（与正式服不同值，避免串号）。**看到 0 分 0 账号是正常的**（空库），不是部署失败。

## 六、冒烟（上线后按顺序点）

- [ ] 无 `?k=` 访问 → 任意路径（页面/接口/POST）统一 nginx 风格 401，无 cookie 无提示
- [ ] 带 `?k=` 的正确链接 → 直接进首页；`curl -s -c /tmp/gq.ck "http://127.0.0.1:8787/?k=<新口令>"` 后带 cookie 访问 `/api/state` 返回 200（口令正确时服务端回 303 + Set-Cookie，curl 不跟随但 cookie 照存）
- [ ] 小测（现 18 题）走完 → 出卡 → 群史彩蛋能答
- [ ] 抽一次卡扣 20 分，图鉴多一张
- [ ] 五子棋：手机 A 建房 → 手机 B 进房 → 各下一子 → 五连判胜
- [ ] 手速 / 卧底 / 画猜 各开一局
- [ ] 注册一个账号 → 退出 → 登录 → 积分和图鉴还在
- [ ] `/state.json`、`/app.py`、`/data/spy_words.json` 全 404；无 cookie 直接打 `/api/state`（GET/POST 都试）→ 401 且响应体与首页 401 一致

## 七、备份

备份对象是两件：`state.json`（账号/积分/图鉴/留言/房间）+ `plays.db`（对局流水/活跃天数/麻将牌谱）。只备 `state.json` 会丢掉游玩历史和牌谱。`plays.db` 是 WAL 模式，运行中另有 `plays.db-wal` / `plays.db-shm`，不能只 `cp plays.db`。

**备份只针对正式服**（8787）。测试服 8788 的数据是调试产物，不在备份范围内，要留就手工 `cp`。

首选沿用停服流程：两个文件放同一时间戳目录。

```bash
systemctl stop group-quiz
cd /opt/group_quiz
d=backup/$(date +%F-%H%M)
mkdir -p "$d"
cp state.json "$d/state.json"
# 标准库 backup API：把 WAL 里未合并的记录一起收进单文件快照，不依赖 sqlite3 命令行
/usr/bin/python3 -c "import sqlite3; s=sqlite3.connect('plays.db'); d=sqlite3.connect('$d/plays.db'); s.backup(d); d.close(); s.close()"
systemctl start group-quiz
```

这行只 import 标准库 `sqlite3`，不 import `app`，系统 `python3` 3.8 可以直接跑；下面的 `ops.py` 仍必须用 miniconda。

`state.json` 与 `plays.db` 必须同批、同目录，不要拿今天的 state 配昨天的日志。恢复：

```bash
systemctl stop group-quiz
cd /opt/group_quiz
d=backup/<时间戳>                       # 换成要恢复的备份目录
rm -f plays.db-wal plays.db-shm          # 本流程的 plays.db 是单文件快照，旧 WAL 必须先清
cp "$d/state.json" state.json
cp "$d/plays.db" plays.db
/opt/miniconda3/bin/python ops.py show <uid>   # 看积分
/opt/miniconda3/bin/python ops.py plays        # 看日志总数
/opt/miniconda3/bin/python ops.py hands        # 看麻将牌谱
chown www-data:www-data state.json plays.db*   # 验证命令可能以 root 生成 -wal/-shm
systemctl start group-quiz
```

三项都对再起服。`show` 按管理手册要求停服执行，`plays`/`hands` 只读。若手工备份时连 `plays.db-wal` 一起拷了，恢复就三件一起放回并跳过 `rm -f`，不能只放主库。迁移到新实例或新目录时同样按这两件恢复；只搬 `state.json` 会丢日志。

**运行中只补 `plays.db`**：`sqlite3.Connection.backup()` 读的是包含 WAL 的一致快照，服务不用停：

```bash
cd /opt/group_quiz
/usr/bin/python3 -c "import sqlite3; s=sqlite3.connect('plays.db'); d=sqlite3.connect('backup/plays-live.db'); s.backup(d); d.close(); s.close()"
```

`state.json` 仍按上面的停服流程（或接受 `save_state` 的原子读）。

**定时任务现状（2026-11-13 实测）**：`gq-backup.timer` 每天 `OnCalendar=*-*-* 04:30:00` + `Persistent=true`；`gq-backup.service` 以 `www-data` 跑一行

```
ExecStart=/bin/sh -c "cp /opt/group_quiz/state.json /opt/group_quiz/backup/state-$(date +%F).json"
```

**它只备 `state.json`，没有 `plays.db`** —— 也就是说对局流水、活跃天数、麻将牌谱每天都没进自动备份，只有手工停服备份才完整。要补齐，别往 systemd 的 `ExecStart` 里堆引号（`%` 还得写成 `%%`），落一个脚本更省事：

```bash
# /usr/local/bin/gq-backup.sh   (chmod +x)
#!/bin/sh
set -e
d=/opt/group_quiz/backup/$(date +%F-%H%M)
mkdir -p "$d"
cp /opt/group_quiz/state.json "$d/state.json"
/usr/bin/python3 - "$d" <<'PY'
import sqlite3, sys
s = sqlite3.connect('/opt/group_quiz/plays.db')
t = sqlite3.connect(sys.argv[1] + '/plays.db')
s.backup(t); t.close(); s.close()
PY
chown -R www-data:www-data /opt/group_quiz/backup
```

单元改成 `ExecStart=/usr/local/bin/gq-backup.sh`，然后 `systemctl daemon-reload && systemctl start gq-backup` 立刻跑一次，`ls backup/` 里应出现同一时间戳目录、里面两件齐全。旧备份不会自动轮转，隔段时间手工清。

```bash
systemctl list-timers gq-backup.timer   # 下次执行时间
ls /opt/group_quiz/backup/              # 现在只有 state-2026-11-xx.json，没有 plays.db
```

30 天玩具，**拉回本机才算备份**（下架前必做）：

```bash
# 服务器：按上面的停服备份生成 backup/<时间戳>/，再打包（下架则备份后不再起服）
tar czf /tmp/gq-data-$(date +%F).tgz -C /opt/group_quiz/backup <时间戳>

# 本机 Git Bash
scp root@<SERVER_IP>:/tmp/gq-data-$(date +%F).tgz "<项目本地路径>/_backup/"
```

别在服务运行时直接编辑 `state.json`——下次 `save_state` 会覆盖掉；要改就停服务改。

## 八、明文 HTTP 的已知边界（拍板记录，2026-11-05）

1. **传输无加密**：密码、通行证 cookie 明文过公网。用户已知情并接受。
2. **建议在群里提醒一句**（可直接贴）：注册别用你常用的密码。
3. 无 DDoS 防护，4Mbps 小水管被打满 = 临时下线，重启服务/等攻击停即可。
4. 下架流程：`systemctl disable --now group-quiz` → 控制台删 8787 防火墙规则 → **按第七节把 `state.json` + `plays.db` 拉回本机** → **先跑一次活动统计**（`python tools/monthly_report.py --csv _backup/report-202612`，见 OPS 第六节）→ 2026-12-04 到期不续费，自动释放。
