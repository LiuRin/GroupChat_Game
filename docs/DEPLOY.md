# 部署清单（腾讯云 Lighthouse · 落地版）

> 2026-11-05 定稿。目标实例已确认：**广州 `lhins-mhusl409`（Ubuntu-fqqI）**，2C2G / 50G SSD / 4Mbps，公网 `106.52.115.47`，**2026-12-04 包月到期**——玩 30 天，到期不续费自动释放。

## 〇、已拍板的决策（别再反复讨论）

| 决策 | 内容 | 拍板时间 |
|---|---|---|
| 无域名 | 不备案、不买证书、不上 nginx | 2026-11-05 用户拍板 |
| HTTP 裸连 | 注册/登录密码明文过公网，已知并接受；出问题兜底 = 积分补偿 | 2026-11-05 用户拍板 |
| 30 天下架 | 2026-12-04 实例到期释放，`state.json` + `plays.db` 提前拉回本机 | 2026-11-05 用户拍板 |

明文 HTTP 的已知边界（详见第八节）：传输无加密、无 DDoS 防护，4Mbps 被打满等于临时下线。

## 一、上线前必改的两件事

| # | 做什么 | 在哪 | 不改的后果 |
|---|---|---|---|
| 1 | **换 `ACCESS_CODE`**——给 16 位以上随机串（如 `gq-7k2m-x9fp-4tqw` 量级），别和群里公开过的任何字符串相同 | `gq/auth.py`（app.py 从它 import；**与 `start.cmd` 两处同步**） | 口令在群里传开，路过的陌生人直接进站。**和 HTTP/HTTPS 无关，照样必须换**。gate 自带防爆破：同 IP 10 分钟内错 30 次后 `?k=` 被整体无视，且错误响应与"没带口令"逐字节一致，枚举者看不出这是个口（2026-11-05 增，隔离实例实测） |
| 2 | 确认静态白名单没被放开 | `app.py` 的 `static_allowed`（`STATIC_EXACT/DIRS/DATA` 三组） | `state.json` / `app.py` 可被直读 = P0 泄露 |

**`state.json` 不上传。** `load_state` 在文件缺失时自建空状态（`app.py:286-287`），全新开服最干净——本地测试账号、测试房间零残留。早期文档里"清 rooms 保留 passes/users"是针对带数据上线的场景，全新开服不需要。

改完 `ACCESS_CODE` 跑自检：

```bash
python -m py_compile app.py validate.py && python validate.py
```

## 二、打包上传

只传代码，不含 `资料/`（125MB）、`state.json`、`PROJECT-BRIEF.md`（内含口令历史，不上服务器）：

```bash
# 本机 Git Bash，项目根执行。gq/（服务端模块包，app.py 只剩壳）、mahjong/（麻将算役库，mj import 它）、
# js/（前端模块）、tools/（rapfi 兼容运行时脚本）、AGENTS.md（跨工具规则）少一个就跑不起来/没法干活
tar czf gq.tgz app.py ops.py index.html validate.py gq/ mahjong/ js/ data/ stickers/ vendor/ tools/ docs/ README.md AGENTS.md
scp gq.tgz root@106.52.115.47:/opt/
```

`tests/` 属本地回归，不上服务器。

服务器依赖：只要系统自带 `python3`，没有 pip install。

## 三、服务器侧

```bash
mkdir -p /opt/group_quiz
tar xzf /opt/gq.tgz -C /opt/group_quiz
cd /opt/group_quiz && python3 -m py_compile app.py && python3 validate.py
# 先前台试跑，确认能起
HOST=0.0.0.0 PORT=8787 python3 app.py
```

浏览器开 `http://106.52.115.47:8787/?k=<新口令>` 确认能进（此时需先完成第四节防火墙放行）。

## 四、防火墙（腾讯云控制台操作，不是服务器命令）

控制台 → 轻量应用服务器 → 该实例 → **防火墙**（Lighthouse 的叫法，不叫安全组）→ 添加规则：

- 应用类型：自定义，协议 `TCP`，端口 `8787`，来源 `0.0.0.0/0`
- 22 端口（SSH）默认已有，别删

## 五、systemd 常驻

`/etc/systemd/system/group-quiz.service`：

```ini
[Unit]
Description=group-quiz
After=network.target

[Service]
User=www-data
WorkingDirectory=/opt/group_quiz
Environment=HOST=0.0.0.0
Environment=PORT=8787
ExecStart=/usr/bin/python3 /opt/group_quiz/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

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

验证（两处都对才算完）：进程环境里有这个变量，`tr '\0' '\n' < /proc/$(pgrep -f group_quiz/app.py | head -1)/environ | grep GQ_RAPFI`；以及 `python tests/gomokuai_tests.py` 的 rapfi 冒烟真走出合法落子 —— 只 `systemctl status` 看着 active 不算数，引擎起不来服务照样 active。

**服务器升级到 glibc ≥ 2.34（如换 22.04）后**：删 `compat/` 与 `run-rapfi.sh`、去掉这行 env，直接跑仓库二进制。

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

**定时任务**：2026-11-05 实际部署用 systemd timer（TAT 禁止写 cron，timer 更可控；`OnCalendar=*-*-* 04:30:00`，`Persistent=true`）。现有 `/etc/systemd/system/gq-backup.service` 只 `cp state.json`，不够：把 `ExecStart` 改成同一时间戳目录下先 `cp state.json`、再用上面的 backup API 生成 `plays.db` 快照；不要在服务运行时直接 `cp plays.db`。

```bash
systemctl list-timers gq-backup.timer   # 下次执行时间
ls backup/                              # 每个时间戳目录里 state.json 与 plays.db 成对
```

30 天玩具，**拉回本机才算备份**（下架前必做）：

```bash
# 服务器：按上面的停服备份生成 backup/<时间戳>/，再打包（下架则备份后不再起服）
tar czf /tmp/gq-data-$(date +%F).tgz -C /opt/group_quiz/backup <时间戳>

# 本机 Git Bash
scp root@106.52.115.47:/tmp/gq-data-$(date +%F).tgz "D:/project/4python/group_quiz/_backup/"
```

别在服务运行时直接编辑 `state.json`——下次 `save_state` 会覆盖掉；要改就停服务改。

## 八、明文 HTTP 的已知边界（拍板记录，2026-11-05）

1. **传输无加密**：密码、通行证 cookie 明文过公网。用户已知情并接受。
2. **建议在群里提醒一句**（可直接贴）：注册别用你常用的密码。
3. 无 DDoS 防护，4Mbps 小水管被打满 = 临时下线，重启服务/等攻击停即可。
4. 下架流程：`systemctl disable --now group-quiz` → 控制台删 8787 防火墙规则 → **按第七节把 `state.json` + `plays.db` 拉回本机** → 2026-12-04 到期不续费，自动释放。
