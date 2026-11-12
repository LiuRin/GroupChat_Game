# vendor/rapfi — 五子棋 AI 引擎（Rapfi）

来源：https://github.com/dhbloo/rapfi ，Release `250615`（2025-06-15）预编译产物。
许可证 **GPL v3**（引擎以独立子进程方式被 Python 服务端调用，未链接进本项目代码）。

文件清单：Windows 引擎 `pbrain-rapfi-windows-avx2.exe`（本机 dev/test）、Linux 引擎
`pbrain-rapfi-linux-clang-avx2`（⚠ 需 glibc 2.34，部署机用 compat 运行时）、NNUE 权重
`mix9svqfreestyle_bsmix.bin.lz4`、旧版模型 `model210901.bin`、精简配置 `config.toml`
（改动说明见文件头）。

本项目侧文档（协议坑 / glibc 判据 / 退化行为）在 [docs/GOMOKU-AI.md](../../docs/GOMOKU-AI.md)；
部署侧（兼容运行时重建）在 [docs/DEPLOY.md](../../docs/DEPLOY.md)「五·补」。
除 `config.toml` 头部注释外，本目录不改上游产物（AGENTS.md vendored 规矩）。
