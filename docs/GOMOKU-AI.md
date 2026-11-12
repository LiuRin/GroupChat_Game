# 五子棋 AI（Rapfi 引擎）——引擎档案与协议坑

> 引擎以独立子进程方式被 `gq/games/gomoku_ai.py` 调用（piskvork 文本协议，stdin/stdout），
> 未链接进本项目代码。本文是本项目侧的协议要点与踩坑记录；引擎文件本体在 `vendor/rapfi/`
> （来源说明在其 README）；部署侧兼容运行时的重建步骤与判据见 [DEPLOY.md「五·补」](DEPLOY.md)。

## 引擎与文件

来源 https://github.com/dhbloo/rapfi ，Release `250615`（2025-06-15）预编译产物，**GPL v3**。

| 文件（`vendor/rapfi/`） | 用途 |
|---|---|
| `pbrain-rapfi-windows-avx2.exe` | Windows 开发机用（本机 dev/test） |
| `pbrain-rapfi-linux-clang-avx2` | ⚠ 新系统上编译的产物，链接需要 **glibc 2.34**；Ubuntu 20.04（glibc 2.31）不能直跑——部署机走 `tools/build_rapfi_compat.sh` 重建的兼容运行时 + `GQ_RAPFI_BIN` 指过去（步骤见 DEPLOY 五·补） |
| `mix9svqfreestyle_bsmix.bin.lz4` | NNUE 权重（无禁手专用，长连也算胜） |
| `model210901.bin` | 引擎自带的旧版模型（config `[model]` 引用，缺失会启动失败） |
| `config.toml` | 精简配置（单线程、64MB 置换表、只带 freestyle 权重，改动说明见文件头） |

- 拉起引擎时 **cwd 必须 = `vendor/rapfi`**（引擎从工作目录读 config.toml 与权重），Popen 必须绝对路径
  （Windows CreateProcess 不按 cwd 解析相对 exe 名）。
- `GQ_RAPFI_BIN` 环境变量可覆盖引擎二进制路径（`gq/games/gomoku_ai.py` 里搜 `GQ_RAPFI_BIN`）。

## piskvork 协议要点（实测踩坑记录）

- 冷启动**必须先 `START 15`**，否则一切命令被 `No game has been started` 拒掉；`START <路数>` → `OK`。
- 坐标 **0 基、逗号分隔**：`BOARD` 后逐行 `x,y,field`（1=引擎己方 / 2=对方 / 3=胜利连线标记），
  以 `DONE` 结束，引擎回一行 `x,y`。
- **不要发 `INFO rule`**：发任何 rule 都会让引擎切到 standard/renju 有禁手权重；
  不发即默认加载 freestyle 权重，正是无禁手口径。
- `RESTART` 清盘 → `OK`；`INFO timeout_turn <ms>` 控制每手时限。
- **`INFO thread_num <n>` 运行时改线程数有效**（2026-11-13 实测，逐请求下发）：D5 用
  2 线程吃满服务器 2 核——实证：同一局面 1 线程 8s 搜不到杀（eval 746），2 线程直接
  看到 `+M65` 必胜线。D3/D4 维持 1 线程，给 HTTP 服务线程留余量（DIFFS.th）。
  时限加码（12s→30s）是体验口子，未拍板不动。
- 引擎输出里夹大量 `MESSAGE ...` 行（搜索深度播报），取 `DONE` 后第一个非 MESSAGE 行即落子。
- 部署侧自检：`echo 'START 15' | ./引擎` 秒回 `OK` 才算过（详见 DEPLOY 五·补）。

## 退化行为（部署后必验）

引擎起不来时 `gomoku_ai` **静默退回随机落子**——页面上看不出异常，但线上表现为
D3-D5 押注 ×25 可被稳赚。所以每次部署 / 换引擎后，务必跑一次上面的协议自检，
再真机下一手 D3 确认 AI 回手合理。
