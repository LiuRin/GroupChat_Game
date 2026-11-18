# 服务器档案（SERVER）

> 2026-11-13 建立（数值均当日对着控制台/TAT 实测，不是估算）。**这份只回答「机器长什么样」**：实例规格、目录布局、两套实例的差异、端口、依赖、容量、隐患。
> 「怎么把代码弄上去」看 [DEPLOY.md](DEPLOY.md)；「日常发分/备份/换口令」看 [OPS.md](OPS.md)。

## 一、实例

| 项 | 值 |
|---|---|
| 产品 / 地域 | 腾讯云 **Lighthouse 轻量应用服务器** / 广州（ap-guangzhou，可用区 **ap-guangzhou-4**） |
| 实例 ID / 套餐 | `lhins-mhusl409` / `bundle_starter_mc_med2_02`（镜像 `lhbp-flkras26` Ubuntu-fqqI） |
| 公网 IP / 内网 | `106.52.115.47` / `10.1.0.17`（无域名、不备案、不上 nginx，见 DEPLOY 第 0 节） |
| 系统 | **Ubuntu 20.04 LTS，glibc 2.31**（这条决定了 rapfi 必须走兼容层，见 DEPLOY 五·补） |
| 规格 | **2 vCPU / 2GB 内存 / 50GB SSD / 4Mbps 带宽**（CPU 有 avx2、无 avx512，引擎选 avx2 版） |
| 登录 | SSH `root@106.52.115.47:22`；服务进程以 `www-data` 跑 |
| 到期 | **2026-12-04 17:19（北京时间），`NOTIFY_AND_MANUAL_RENEW`**，不续费自动释放 |
| 定位 | 30 天玩具站，不追求高可用：无负载均衡、无多机、无容器 |

> **Lighthouse ≠ CVM**：控制台里改的是「防火墙」，不是「安全组」；服务器内 `ufw` 默认没启用，别在那儿加规则白忙。

## 二、两个实例（一台机器跑两套，2026-11-09 起）

> **2026-11-18 测试服已下线**：8788 端口、`group-quiz-test` 单元、`/opt/group_quiz_test` 目录、防火墙 8788 规则、以及 `/opt/gq_test_*` 旧备份全部删除，这台机器**现在只跑正式服 8787**。唯一留底 `root@/opt/gq_test_final_20261118.tgz`（18M，含代码 + state + plays）。下表"测试服"列保留作历史记录与恢复参考（恢复步骤见 [DEPLOY.md](DEPLOY.md) 五·附二）。

| 项 | 正式服（群友在用） | 测试服（2026-11-18 已下线） |
|---|---|---|
| 端口 | **8787** | **8788** |
| systemd 单元 | `group-quiz` | `group-quiz-test` |
| 目录 | `/opt/group_quiz` | `/opt/group_quiz_test` |
| 数据 | `state.json`（群友真实数据：账号/通行证/积分/图鉴/留言）+ `plays.db` | **空库起步**，与正式服互不相干 |
| 口令 / SECRET | `ACCESS_CODE=gq-59782950608fc70f`（README 已公开） | 独立一套：`gq-test-20261109` / `gq-test-9f3a72c1` |
| 用途 | 真实群友 | 试新功能、验证部署流程 |
| 推送策略 | 默认只推这台 | 用户点名才推（2026-11-11：「他们压根也不测」） |

**铁律：测试服唯一不可覆盖的文件是 `gq/auth.py`。** 它有独立的 `SECRET` 与进站口令，覆盖会串号——测试服的 cookie 变成正式服能认的、两边口令互相混。推完必须复查 md5 仍是 `7fe0b0e`：

```bash
md5sum /opt/group_quiz_test/gq/auth.py
```

其余文件两套完全同源（同一份 git 提交）。**给谁发分/改数据没说哪台时先问，不许默认 8787。**

## 三、目录布局（`/opt` 下都有什么，2026-11-13 实测）

```
/opt/group_quiz/               正式服  32M（代码 + state.json + plays.db + access.log + backup/）
/opt/group_quiz_test/          测试服  27M（同上，auth.py 独立）
/opt/miniconda3/               1.2G   **服务的解释器就是它**（/opt/miniconda3/bin/python，3.14.9）
/opt/node-v20.18.1-linux-x64/  168M   Node 20.18.1（/usr/local/bin/node 软链）
                                      炒股2 已从 main 拆出，当前代码用不到；留给 stock2-dev
/opt/gq_code_bak_*.tgz         每次部署前的代码打包备份，单个 ~5.7M，现存 10+ 个
/opt/gq_state_bak_*.json       同上，数据快照（含密码哈希，等同 state.json，别外传）
/opt/gq_test_*_bak_*           测试服的同款备份
/opt/gq_stock2_test_removed_1112.tgz  炒股2 测试实例移除时的代码备份

/etc/systemd/system/group-quiz.service        正式服
/etc/systemd/system/group-quiz-test.service   测试服
/etc/systemd/system/gq-backup.service/.timer  每日 04:30 备份（现状只备 state.json，见下）
```

**systemd 单元实测内容**（`systemctl cat`，2026-11-13）：

| 项 | 正式服 | 测试服 |
|---|---|---|
| `User` / `WorkingDirectory` | `www-data` / `/opt/group_quiz` | `www-data` / `/opt/group_quiz_test` |
| `ExecStart` | `/opt/miniconda3/bin/python /opt/group_quiz/app.py` | `/opt/miniconda3/bin/python /opt/group_quiz_test/app.py` |
| `Environment` | `HOST=0.0.0.0`、`PORT=8787`、`GQ_RAPFI_BIN=.../vendor/rapfi/run-rapfi.sh` | 同上，端口 `8788`、路径带 `_test` |
| `Restart` | `on-failure` / `RestartSec=3` | 同 |

> **`ExecStart` 必须是 miniconda 的 python，不是 `/usr/bin/python3`。** 系统自带的是 **3.8.10**，而 `mahjong/` 算役库用了 `match` 语法（3.10+），用系统 python 起 `app.py` 直接 SyntaxError。换机时漏了这条 = 服务起不来。（DEPLOY 旧模板写的是 `/usr/bin/python3`，2026-11-13 已按实际改正。）

## 四、端口矩阵

| 端口 | 用途 | 对外 | 状态 |
|---|---|---|---|
| 22 | SSH | 是 | 默认规则，别删 |
| 80 | HTTP | 否 | 默认规则是 **DROP**，没装 nginx，别误以为漏配 |
| **8787** | 正式服 | 是 | 防火墙放行 `0.0.0.0/0` |
| **8788** | 测试服 | 是 | 防火墙放行 |
| ~~8790~~ | 炒股2 正式实例 | — | 2026-11-12 随 main 拆出移除 |
| ~~8791~~ | 炒股2 测试实例 | — | 同上：进程、systemd 单元、防火墙规则三者都已删 |

## 五、运行时依赖（刻意保持极少）

| 依赖 | 谁需要 | 说明 |
|---|---|---|
| **`/opt/miniconda3/bin/python`（3.14.9）** | **`app.py` 本身（单元 ExecStart）** | `mahjong/` 用了 `match` 语法要 3.10+；手工跑 `ops.py` 也用它。系统 `/usr/bin/python3` 是 **3.8.10，起不了服务**（2026-11-07 实测） |
| 系统 `python3` 3.8 | 备份脚本里那行 `sqlite3` 快照 | 只 import 标准库，能跑；**别用它跑 app.py / ops.py** |
| Node 20 | 当前 main 不需要 | 只有 `stock2-dev` 分支的炒股2 要 |
| `vendor/rapfi/compat/` + `run-rapfi.sh` | 五子棋 D3-D5 | **不在 git**，由 `tools/build_rapfi_compat.sh` 生成 |

Python 侧**零第三方依赖**（没有 pip install、没有 venv）：miniconda 只是提供一个 3.10+ 的解释器，包全是标准库。没有 nginx、没有 Docker、没有常驻数据库（`plays.db` 是 sqlite 文件）、没有 Redis。**换机时不用背一堆安装步骤，这点是设计目标**——但解释器版本这条别漏。

## 六、防火墙（Lighthouse 控制台，2026-11-13 实测规则）

| 端口 | 协议 | 动作 | 说明 |
|---|---|---|---|
| 8787 | TCP | **ACCEPT** | `group-quiz 互动站`（正式服） |
| 8788 | TCP | **ACCEPT** | `group-quiz 测试服` |
| 22 | TCP | ACCEPT | Linux SSH 登录，默认规则别删 |
| 80 | TCP | DROP | 默认规则，无 nginx 用不到 |
| — | ICMP | DROP | ping 不通是正常的，不代表机器挂了 |

控制台 → 轻量应用服务器 → 实例 → **防火墙** → 添加规则：应用类型「自定义」、协议 `TCP`、端口 `8787` / `8788`、来源 `0.0.0.0/0`。

- 8787 与 8788 都是**明文 HTTP 裸连**，没有证书（DEPLOY 第八节拍板记录）。
- 4Mbps 是被打满就下线的量级，没有 DDoS 防护。

## 七、容量与增长（真正会咬人的地方）

2026-11-13 实测：**系统盘 50G 用了 7.0G（15%），可用 41G**；本月流量包 **300GB 用了 4.0GB**（`NETWORK_NORMAL`）。

| 占地方的 | 体积 | 说明 |
|---|---|---|
| `/opt/miniconda3` | **1.2G** | 只为要个 3.10+ 解释器，是磁盘最大单项；换机时也可用系统装 python3.10 替代 |
| `/opt/node-v20.18.1-linux-x64` | 168M | 当前 main 用不到；确认不走 stock2 就能删 |
| 部署备份 `/opt/gq_*_bak_*` | 30+ 个文件、约 150M | **每次部署新增一份，不自动清**，隔段时间手工删旧的 |
| `/opt/group_quiz` / `_test` | 32M / 27M | 其中 `vendor/` 占大头（rapfi 权重 10MB + 两平台二进制 4MB） |
| `backup/` 目录 | 996K / 8 份 | 现状每天只备 `state.json`（见下），所以小 |

- **流量**：Lighthouse 套餐按月给，超了限速。查余量去控制台实例详情页「流量包」，不要猜。
- 现况自查：

```bash
df -h /                                # 50G 用了多少
du -sh /opt/* 2>/dev/null | sort -h    # 谁在占地方（miniconda 与 bak 通常排前面）
ls /opt/group_quiz/backup | wc -l      # 备份份数（只有 state-*.json 就说明 plays.db 没在备）
systemctl list-timers gq-backup.timer  # 备份下次什么时候跑
```

> **自动备份的现状有个缺口（2026-11-13 实测）**：`gq-backup.service` 的 ExecStart 是
> `cp /opt/group_quiz/state.json /opt/group_quiz/backup/state-$(date +%F).json`，
> **只备 `state.json`，没有 `plays.db`**——也就是对局流水、活跃天数、麻将牌谱每天都没进备份。
> 手动停服备份（DEPLOY 第七节）是完整的；要补自动备份按那里给的写法改 ExecStart。

> 2026-11-13 修掉一个白费流量的口子：`vendor/<子目录>/<任意文件>` 原本全放行，`vendor/rapfi/` 下的引擎二进制与 10MB 权重（约 14MB）能被公网反复下载。现在白名单只认 `.svg` / `.js`（见 RULES 第 3 节）。

## 八、日志与排障入口

| 想看什么 | 命令 |
|---|---|
| 服务起没起、崩没崩 | `journalctl -u group-quiz -n 100`（测试服换 `group-quiz-test`） |
| 谁在扫端口/试口令 | `cd /opt/group_quiz && python3 ops.py scan`（**只读 access.log，不用停服**） |
| 备份有没有跑 | `systemctl list-timers gq-backup.timer` + `ls /opt/group_quiz/backup/` |
| 引擎活不活 | `cd /opt/group_quiz/vendor/rapfi && echo 'START 15' \| ./run-rapfi.sh` → 秒回 `OK` |
| 进程有没有拿到引擎变量 | `tr '\0' '\n' < /proc/$(pgrep -f group_quiz/app.py \| head -1)/environ \| grep GQ_RAPFI` |
| 端口在不在听 | `ss -lntp \| grep -E '8787\|8788'` |

`access.log` 里含群友试出来的口令明文（进站成功的也记），**跟 state.json 一个待遇，别外传、别贴群**。

## 九、换机 / 重建 checklist

1. 同规格新实例（2C2G 起步够 20 人；带宽 4Mbps 是体验下限）
2. **解释器：要 Python 3.10+**（系统自带 3.8 不够，`mahjong/` 用了 `match`）。现网是 miniconda 3.14，也可以 `apt install python3.10`——装完把单元 `ExecStart` 换成它的绝对路径
3. 传代码 → 起前台验证 → systemd 常驻（DEPLOY 二~五）
4. rapfi 兼容层：`sh tools/build_rapfi_compat.sh /opt/group_quiz/vendor/rapfi` + 单元加 `GQ_RAPFI_BIN`（DEPLOY 五·补）
5. 恢复 `state.json` + `plays.db`（两件必须同批，DEPLOY 第七节）
6. 防火墙放行 8787 / 8788
7. 跑冒烟清单（DEPLOY 第六节）+ `tests/gomokuai_tests.py` 的 rapfi 冒烟
8. 测试服：同一流程，改目录/端口/单元名，**`gq/auth.py` 用自己那套、别覆盖**

## 十、已知隐患（带日期，别当新发现）

| 隐患 | 后果 | 现状 |
|---|---|---|
| 明文 HTTP | 密码/cookie 过公网 | 2026-11-05 已知情接受，兜底 = 积分补偿 |
| 引擎静默退化 | D3-D5 假高手，押注 ×25 可稳赚 | 兼容层 + 环境变量已配；**换机漏配就复发** |
| 测试服 `gq/auth.py` 被覆盖 | 两边 cookie 串号、口令互认 | 推完必查 md5 `7fe0b0e` |
| `/opt/gq_*_bak_*` 累积 | 占盘 | 手工清，无自动轮转 |
| 2026-12-04 到期释放 | 全部数据消失 | 到期前必须按 DEPLOY 第七节拉回本机（`state.json` + `plays.db`） |
