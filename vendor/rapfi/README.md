# vendor/rapfi — 五子棋 AI 引擎（Rapfi）

来源：https://github.com/dhbloo/rapfi ，Release `250615`（2025-06-15）预编译产物。
许可证 **GPL v3**（引擎以独立子进程方式被 Python 服务端调用，未链接进本项目代码）。

文件清单：
- `pbrain-rapfi-windows-avx2.exe` — Windows 开发机用（本机 dev/test）
- `pbrain-rapfi-linux-clang-avx2` — Linux 服务器用（部署机需 chmod +x，git 里以 100755 落库）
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
