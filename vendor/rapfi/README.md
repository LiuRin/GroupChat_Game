# vendor/rapfi — 五子棋 AI 引擎（Rapfi）

来源：https://github.com/dhbloo/rapfi ，Release `250615`（2025-06-15）预编译产物。
许可证 **GPL v3**（引擎以独立子进程方式被 Python 服务端调用，未链接进本项目代码）。

## 部署服务器环境（2026-11-12 实测，后续会话必读）

- **生产服务器：Ubuntu 20.04，2 核 2G，glibc 2.31**（对应 libstdc++ 也是老版，GLIBCXX 上限低）。
- 库里自带的 `pbrain-rapfi-linux-clang-avx2` 是**在新系统上编译的**：链接需要 **glibc 2.34**
  （缺 `GLIBC_2.32 / 2.33 / 2.34` 符号）与新 libstdc++（缺 `GLIBCXX_3.4.29+`），
  **直接拷到 20.04 跑不起来**，报错形如 `version 'GLIBC_2.34' not found`。
- 解决口径（2026-11-12 部署会话已走通）：**换 20.04 兼容的引擎二进制**（低版本系统编译的
  产物或服务器上自编译），用环境变量 `GQ_RAPFI_BIN` 指到兼容版路径——别覆盖库内这个文件名，
  免得 git 里又带进一份只兼容单一服务器的二进制。兼容版已下载并实测正常。
- **每次部署/换引擎后的通用检查**：先在服务器上手动喂一条协议确认能跑
  （`echo 'START 15' | ./引擎二进制`，回 `OK` 才算过），再启动服务；Windows 开发机
  （本机 win32）用自带 `pbrain-rapfi-windows-avx2.exe` 无此问题。

文件清单：
- `pbrain-rapfi-windows-avx2.exe` — Windows 开发机用（本机 dev/test）
- `pbrain-rapfi-linux-clang-avx2` — ⚠ 需 glibc 2.34，**Ubuntu 20.04 服务器不能直接用**（见上节）
- `mix9svqfreestyle_bsmix.bin.lz4` — NNUE 权重（无禁手专用，长连也算胜）
- `model210901.bin` — 引擎自带的旧版模型文件（config [model] 引用，缺失会启动失败）
- `config.toml` — 精简配置（单线程、32MB 置换表、只带 freestyle 权重，改动说明见文件头）

协议：piskvork 文本协议（stdin/stdout）。要点（实测踩坑记录）：
- 坐标 **0 基、逗号分隔**：`BOARD` 后逐行 `x,y,field`（1=引擎己方 / 2=对方 / 3=胜利连线标记），
  以 `DONE` 结束，引擎回一行 `x,y`。
- **不要发 `INFO rule`**：发任何 rule 都会让引擎切到 standard/renju 有禁手权重；
  不发即默认加载 freestyle 权重，正是无禁手口径。
- `START <路数>` → `OK`；`RESTART` 清盘 → `OK`；`INFO timeout_turn <ms>` 控制每手时限。
- 引擎输出里夹大量 `MESSAGE ...` 行（搜索深度播报），取 `DONE` 后第一个非 MESSAGE 行即落子。
