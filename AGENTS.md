# AGENTS.md — 项目级开工规则（规则层）

> 跨工具共享的**规则层**：只管"什么文件写到哪、写完连哪些账"。
> 读序：`~/AGENTS.md`（机器级）→ **本文件** → `PROJECT-BRIEF.md`（结论层）→ `docs/RULES.md`（修改规矩）。**凡做设计或新增功能，开工前还必须读 `docs/DESIGN.md`。**
> 定稿 2026-11-12。改规矩在本文件改，BRIEF 只记一条带日期的结论。

## 开工先查重（项目记忆在哪）

这项目迭代快，**你想干的事大概率已经被做过或已被拍板否决**。任何任务动手前先查，查到就停，别重复施工：

1. `docs/ISSUES.md` — 唯一权威进度：一拍板清单 / 二在做 / 四已立项 / **六明确不做** / **七归档索引（编号→一句话→commit）** / 八可复用的坑
2. `PROJECT-BRIEF.md` — 结论层：带日期的验收结论与拍板背景（grep 关键词比通读快）
3. `git log --oneline` + `git status` — 最近改了什么、有没有未提交的并行工作

## 文档索引（按任务对号入座）

| 要干什么活 | 读哪个 |
|---|---|
| 项目是什么、怎么跑 | `README.md` |
| 总索引 + 文件地图 | `docs/INDEX.md` |
| 修改硬约束（重启 / 白名单 / 安全红线 / 提交规范） | `docs/RULES.md` |
| 加接口 / 改接口 | `docs/API.md` |
| 改 `state.json` / `data/*.json` 字段 | `docs/DATA.md` |
| 加新游戏 / 改 `gq/*` 系统模块 | `docs/SYSTEM.md`（注册表协议、架构铁律） |
| **任何设计 / 新增页面、游戏或功能；改 UI、交互、视觉、文案、响应式** | **`docs/DESIGN.md`（全站 UI / 交互设计指南，开工前必读，按 §13 清单验收）** |
| 开工前防撞车 / 改架构 | `docs/ARCHITECTURE.md`（多 agent 守则、「修 bug 先拆分」） |
| 部署 / 运维管理 | `docs/DEPLOY.md` / `docs/OPS.md` |
| 服务器是什么配置、两台实例差在哪、换机要做什么 | `docs/SERVER.md`（机器档案：规格/目录/端口/依赖/容量/隐患） |
| 找活干、报进度、报障 | `docs/ISSUES.md` |
| 历史结论、拍板的来龙去脉 | `PROJECT-BRIEF.md`（带日期条目） |
| 旧评估存档 | `docs/archive/`（只读，不改） |

## 设计与新增功能门禁（必读）

凡涉及**设计、交互、视觉、文案，或新增页面 / 游戏 / 功能**，动手前必须读 `docs/DESIGN.md`，并按其第 13 节做状态设计与验收。纯后端新增功能也要先检查是否会产生用户可见的入口、状态、反馈或流程。

只有无用户可见变化的内部重构 / bugfix 可不读；但不得顺手改 UI。玩法允许专属表现，确需偏离全站规范时，必须在变更说明里写清理由、影响范围和验收结果。

## 根目录写入规则

根目录曾经 41 个条目，大头是历批游戏测试 + 运行时备份堆积（2026-11-12 盘点）。新增任何文件前先对号入座，**对不上号的就不进根目录**：

| 要写什么 | 写到哪 | 规则 / 原因 |
|---|---|---|
| 服务与工具入口 | 根目录，仅限固定清单：`app.py` `ops.py` `validate.py` `regress.py`（+ 其基线数据 `regress_baseline.json`）`start.cmd` `index.html` | 入口层封清单，不新增根目录 `.py`；`regress.py` 是接口回归工具，性质同 `validate.py` |
| 测试 | `tests/<名字>_tests.py`（如 `tests/liar_tests.py`） | 每批游戏 1–2 个测试，堆根目录必乱。公共底座（`Srv` 隔离服务器、`_acc` 等帮手）只放 `tests/scenario_tests.py`，别的测试 import 它，不许复制一份 |
| 运维 / 部署脚本 | `tools/<名字>.(sh\|py)`（如 `build_rapfi_compat.sh`、`monthly_report.py`） | 不在启动路径上的脚本都放这里，**不进根目录**；任何人在服务器上要用的一次性运维脚本同理，写完登记 `docs/INDEX.md` 的 `tools/` 表 |
| 测试的自定位 | 测试开头 `sys.path.insert(0, 项目根)` | 保证 `python tests/xxx_tests.py` 从任意 cwd 都能跑、都能 import `gq/` |
| 文档 | 结论 → `PROJECT-BRIEF.md`（带日期）；细节 → `docs/`；改完连账见 `docs/RULES.md` 第 9 节 | |
| 第三方 vendored | 前端/引擎 → `vendor/`；Python 库 → `mahjong/`（历史位形，新库一律进 `vendor/`） | 必须附 LICENSE + 来源说明（`VENDORED.md` / `README.md`）；`vendor/` 内容不改 |
| 词库 / 配置数据 | `data/*.json` | 改字段连 `docs/DATA.md` |
| 前端逻辑 | `js/<game>.js` 逐游戏一文件 | `js/boot.js` 是公共冲突面（见 ARCHITECTURE.md） |
| 静态贴图 | `stickers/` | 路径写死，动前看 RULES 第 1 节 |

## 运行时产物（根目录常见，不算乱）

`state.json`、`state.json.lock`、`plays.db`（含 `-shm/-wal`）、`*.log`、`__pycache__/`、`.tmp/`、`_tmp_regress/` 是运行时生成，`.gitignore` 已挡。看见了**别提交、别顺手删**（state.json / plays.db 是线上数据）。

- 备份文件（`state.json.bak-*` 这类快照）**一律写 `_backup/`**，不堆根目录。命名带日期和原因：`state.json.bak-20261112-名字-原因`。
- 新的运行时产物文件名模式出现时，顺手补 `.gitignore`。
- `access.log` 等日志自生长（超 5MB 自动轮转 `.1`），定期清即可，内容含口令明文不外传。

## 一次性文件

预览页 / 实验 HTML（如 `mines-fx-preview.html`）验收完即删；要留档就进 `docs/`，不留根目录。大体积素材、含隐私的原始数据进 `资料/`（不进 git）。

## 连带同步（最容易漏的）

| 动作 | 必须连做 |
|---|---|
| 根目录新增"跑 `app.py` 必需"的文件/目录 | 同步 `regress.py` 的 `COPY_FILES` / `COPY_DIRS`，否则隔离实例缺文件，回归基线是假的 |
| 移动/重命名测试 | 修 import 它们的测试（现在 `liar_tests` 等从 `scenario_tests` import）+ 该测试在文档里的跑法 |
| 新增 `.gitignore` 条目 | 对应文件若已被跟踪，先 `git rm --cached` |
| 新增根目录/顶层文件 | 登记 `docs/INDEX.md` 文件地图 |
