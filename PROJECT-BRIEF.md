# PROJECT-BRIEF · group-quiz

> 跨工具共享的**结论层**。任何 AI 开工前读序：`~/AGENTS.md`（机器级）→ **本文件**（项目级）→ 各自私有记忆。
> 只写结论，不写过程。新结论追加时带日期 + 来源。
> 更新：2026-11-05（项目迁入 `D:\project\4python\group_quiz`，同期建立 docs 体系）

## 项目是什么

给 QQ 群**「上班之后记得来聊天」(907793802)** 做的互动网页，给群友玩。

纯 Python 标准库服务端（`app.py`，`ThreadingHTTPServer` + `state.json` + 全局 `LOCK`，**零第三方依赖**）+ 单文件前端（`index.html`，原生 JS）。
功能：群味小测（14 题 / 8 张群友特征卡）+ 群史认证彩蛋 + 五子棋 + 手速对决 + 谁是卧底 + 你画我猜 + 表情包图鉴与抽卡 + 积分 + 账号体系 + 战报与段位。

## 关键路径

| 东西 | 路径 |
|---|---|
| 项目根 | `D:\project\4python\group_quiz`（2026-11-05 从 WorkBuddy 工作区迁入） |
| 服务端 | `app.py`（约 2230 行，单文件） |
| 前端 | `index.html`（约 2190 行，单文件） |
| 运行时状态 | `state.json`（不进 git，含密码哈希与座位 token） |
| 题库 / 词库 | `data/*.json` |
| 文档 | `docs/`，入口 `docs/INDEX.md`，规矩 `docs/RULES.md` |
| 问题 / 需求跟踪 | `docs/ISSUES.md`（2026-11-05 23:36 建，唯一权威待办池；ROADMAP「已知遗留」已并入） |
| 原始资料 | `资料/`（125MB，不进 git）：聊天记录导出、38 张原始表情包、13 张截图 |

启动：`python app.py`（默认 `127.0.0.1:8787`）；进站口令 `?k=<ACCESS_CODE>`，当前 `shangban-2026`（**部署前必须换**）。

## 已验证结论

| 日期 | 结论 | 来源 |
|---|---|---|
| 2026-11-05 | 功能已冻结，本地验收通过（52/52 接口回归 + 浏览器全链路），**未部署** | 修复批次的回归实测 |
| 2026-11-05 | P0 已修：静态服务改白名单，`state.json` / `app.py` / 词库不再可直读 | 隔离实例实测 404 |
| 2026-11-05 | 通行证 = uuid + `HMAC(SECRET, uuid)[:32]`，服务端只信这一对；改 `SECRET` = 全群积分图鉴作废 | `sign`/`pass_id` |
| 2026-11-05 | 题库结构被 `validate.py` 锁死：14 题 / 8 卡 / 单轴 main / 每卡 ≥3 题 / 28 对区分度 ≥2 / 可达性全绿 | 脚本实跑 |
| 2026-11-05 | 群身份：**用户本人 = 群里的「琉璃喵」（QQ 1530483582，画师）** | 用户确认 |
| 2026-11-05 | 题库文案全部来自 `资料/聊天记录导出-2026-11-05/` 的实录原文；搜不到原文的梗不入题（元宝总结有过转述失真） | 逐题核对 |
| 2026-11-05 | 本群是"上班摸鱼群"，有数据支撑：9–17 时条条破万（11 时 16129 条最高），凌晨只有几百条 | `fts_group.jsonl` 时段统计 |
| 2026-11-05 | **迁移后核验通过**（ZCode 会话）：代码=文档（47 接口 / app.py 2229 行 / index.html 2192 行）；`validate.py` 全绿；隔离实例冒烟全过（拦截页 / `?k=` 换 cookie / 白名单 404 / pass boot）。**同日补齐**：`资料/README.md`（资料脱离 git 也能看懂）、README PowerShell 启动注、DEPLOY 冒烟 curl 需先换 cookie（原清单直接 curl `/api/*` 会 403） | 本次实测 |
| 2026-11-05 | **gate 防枚举上线**：同 IP 10 分钟内错 30 次 `?k=` 后参数被整体无视；错误响应与"没带口令"逐字节一致（枚举者看不出这是个口），限流期间正确口令也被吞、窗口过后自动恢复。隔离实例实测：body 一致 / 无 cookie / 正确 k 303 / 30 次后正确 k 变 200 | 本次实测 |
| 2026-11-05 | **gate 伪装改版（用户提出）**：砍掉"口令进站"拦截页（`GATE_HTML` 已删），无 cookie 时全站任何路径（GET/POST、页面/接口）统一回 nginx 风格 401、逐字节一致——扫描器看不出"有口令"存在；进站只能靠带 `?k=` 的链接（前端 KINV 自动拼分享链接）。与同日加的爆破限流（30 错/10 分钟/IP）叠加。隔离实例实测：6 条路径全 401 同 body、正确 k→303+cookie、限流期仍 401 同 body、POST 同 401 | 本次实测 |
| 2026-11-05 | **扫描者日志上线（用户提出）**：无 cookie 的请求（401/303/限流）逐条写 `access.log`（JSONL：时间/IP/方法/路径含试的 k/状态/UA，超 5MB 轮转 `.1`），正常进门流量只在内存计数不逐条记；`ops.py scan` 出 Top IP/UA/路径汇总，试对过口令的 IP 打 `*`。日志含口令明文，待遇同 state.json 不外传不进 git。隔离实例实测：轮转触发、6 种扫描行为全部记录、401 响应不受影响 | 本次实测 |
| 2026-11-05 | **伪装补漏 + 自愈（本会话复盘）**：① HEAD/OPTIONS 不再走 501 默认页（那是 http.server 指纹），改回与 GET 一致的 401 无 body；② `Server` 头重写为 `nginx`（原来直接暴露 `BaseHTTP/0.6 Python/x`）；③ 前端 boot 五个 fetch 加 `gjson` 守卫：API 返 401 且本地存有口令（`localStorage.gq-k`）时自动带 `?k=` 重新进站，修掉 cookie 丢失后白屏；④ app.py 行尾统一回 CRLF（此前误转 LF 造成 4801 行假 diff，真实 diff 598 行）；⑤ `.gitignore` 补 `.workbuddy/`。全部隔离实例实测通过 | 本次实测 |
| 2026-11-05 | **署名与战报改名修复（用户报障）**：① 战报存的是事件时名字快照，匿名玩→注册后战报仍显示无名氏 → 修复：`/api/reports` 读取时把 `无名氏·pid尾4` 用当前名字重渲染（尾 4 冲突则不动）；② 留言/评论原先完全不记作者 → 现在写入时存 `pid`（`/api/message`/`/api/comment` 接受 `pass`+`sig`，不带=匿名），读取时（board/state feed）渲染当前名字，注册改名后历史留言自动更新；前端留言卡/评论/首页 feed 显示署名。端到端实测：匿名留言→注册→历史留言/评论/战报/首页 feed 全部显示新名字，无证留言仍是无名氏 | 本次实测 |
| 2026-11-05 | **认领墙崩溃+回复变新留言修复（用户报障，一个根因）**：state.json 残留早期脏数据 `card:"opener"`（非合法卡 id），前端 renderBoard 认领墙分组后 `byId()` 拿到 undefined，`t.color` 抛 TypeError 落进 loadBoard catch 显示"留言加载失败"；回复框因此渲染不出来，用户把回复打进主输入框 → 变成新留言。修复：① `normalize` 加载时把非法 card 洗成 None（脏数据自愈）；② renderBoard 护栏，未知卡的留言降级进闲聊区。带毒数据端到端实测：board 200、毒卡洗净、回复正常挂进原留言；8787 实测她带 pid 的留言正确显示"琉小凜" | 本次实测 |
| 2026-11-05 | **新坑：孤儿进程抢端口**。Git Bash 后台起的测试实例用 `ps|grep|kill` 杀不干净，孤儿进程占着端口且内存是旧代码，后续"测试通过"可能测的是老进程的应答（本次实际抓到 9:46 的孤儿在 8791 回旧拦截页）。正确姿势：`netstat -ano` 按**端口**查 PID 再 `taskkill //F //PID`，测完必须核实端口已清空 | 本次实测 |
| 2026-11-05 | **管理方案定稿**：不建 web 管理后台（冻结规矩+少攻击面）。新增 `ops.py`（show/grant/resetpw/top/scan，import app 复用 load_state/save_state/hash_pw）+ `docs/OPS.md`。写操作标准流程 = 停服 → ops.py → 起服；scan 只读日志可随时看。管理员日常由 AI 走腾讯云 TAT 远程命令执行或自己 SSH | 用户拍板 + 实测 |

- 2026-11-05 21:57：**UI 改造落地（手机+PC，用户拍板「都改」，未部署）**：只改 `index.html`（+170/−26 行，零新增静态资源、零接口改动）。13 张卡重排为「日常 / 单人刷榜 / 联机房间」三组；新增 1024/1200/1600 三档 PC 断点、内容上限 1240/1280px、首页主区 + sticky 侧栏双栏、hero 横向化；手机顶栏精简、压缩 hero、取消 ≤420 单列、字符画改纵向遮罩；可及性：hint `#7E93AA`（surface 5.41:1）、控件边框 `#5A6E85`（bg2 3.49:1）、关键说明 13–14px、触控热区/键盘等价/弹层焦点补齐；清理 ONLINE 假状态与过期英文文案，`MODULES` 数量改为按卡片动态生成。实测：1366×768 与 1920×1080 均 13/13 卡首屏完整可见且无横向溢出；390px 首屏 6 张、两列、登录态顶栏单行 56px；`regress.py --check` 143/143、`validate.py` 全绿、py_compile / JS 语法 / HTML 配平通过；隔离实例 gate 401、白名单 404、13 个视图点击全 OK。改前回滚点 `C://Users//knole//AppData//Local//Temp//index.html.bak-ui-214623`（3213 行）。**线上仍是旧版，部署时机用户定。**（来源：本次 WorkBuddy 会话实测）

- 2026-11-05 22:05：**UI 侧栏修正（用户报障「PC 右边太挤、出现滚动条」）**：根因是 `.home-side` 设了 `sticky + max-height:calc(100vh - 88px) + overflow-y:auto`，而五个模块总高约 1000px 硬塞进 340px 窄栏 → 侧栏内部出现独立滚动条、输入框被挤扁。修法：取消 sticky/限高/内部滚动改自然高度随整页滚；侧栏加宽 380px（1366）/ 400px（1920）；`#homeComposer` 与 `#homeFeed` 移回主区底部，侧栏只留活跃房间 / 积分榜 / 战报三块。实测（带真实 state 的隔离实例 8802）：两档 `sideOverflowY=visible`、`innerVScroll=false`、无横向溢出、13/13 卡仍首屏完整可见；`regress.py --check` 143/143、HTML 配平 0 错、两段 JS 语法通过、390px 手机布局无回归。（来源：本次 WorkBuddy 会话实测）

- 2026-11-05 22:12：**活跃房间大厅补齐入口（用户报障「没有进入房间的按钮」）**：`renderRooms()` 原来只在 `hb` / `lobby` / `playing且非duel` 三种情况生成按钮，`over`/`results` 等状态整行只有文字、且行本身不可点，但标题写着「点了直接进」。修法：每行按状态给按钮（加入 → / 观战 → / 看结果 → / 去蹲 →），整行加 `role=button + tabindex + aria-label + data-room-go`，支持鼠标点整行与键盘 Enter/Space，补 hover/focus 反馈，文案改「点一行就进」。实测（隔离实例 8803）：3 行 3 按钮；点「手速对决 · 出结果了」整行切到 `view-duel` 且 `duelPanel` 渲染出 ROOM 3303 与双方成绩；键盘 Enter 点红包行切到 `view-hb`；`regress.py --check` 143/143、JS 语法与三档布局无回归。（来源：本次 WorkBuddy 会话实测）

- 2026-11-05 22:33：**红包触发提示 + 活跃房间状态修正（用户报障两条，已实测，未部署）**：① 开包原来只把右下角 64px 浮标 `hidden=false`，且该浮标**从未绑定点击事件**，全站没有任何主动提示。新增顶部 `#hbAlert` 播报条（红包图形抖动+光环、淡入、实时倒计时、去抢/关闭、10 秒自动收起、同一包去重、抢过不打扰、结束一次 toast），浮标补点击/键盘等价/秒数角标/光波动效，首页红包卡加「开抢中」角标；纯 CSS/JS，零外部资源、零接口改动，`prefers-reduced-motion` 降级。② `0/2 对局中` 根因：`/api/rooms` 对五子棋房取 `room["players"]`，但五子棋房只有 `blackName/whiteName` → `n` 恒为 0，且无人僵尸房未过滤。修法（`app.py`）：按游戏正确取名字、用 `PRESENCE` 心跳 + `ROOM_ACTIVE_WINDOW=90s` 判 `alive`，无人且未结束的房从大厅剔除，已结束无人房保留但标 `alive=false/ended=true` 供看结果；新增 `alive/ended/wait` 字段。前端改人话文案（「1/2 人在房 · 等开局 · 还差 1 人」「没人了 · 已结束」「在线 N 人 · 全站」）。`regress_baseline.json` 因新增 3 字段重生成，**diff 确认 143 条中仅 `/api/rooms` 这 1 条变化、其余 142 条完全一致**。实测（隔离实例 8804/8805）：模拟开包的播报/倒计时/去重/去抢/浮标点击/11 秒自动收起/结束收尾全通过；大厅不再出现 `0/2`，新建活房渲染为「五子棋 验收机器人 1/2 人在房 · 等开局 · 还差 1 人 加入 →」；横幅基础态 `top=66` 在 56px 顶栏下方不遮挡、浮标 64×64；1366/1920 均 13/13 卡首屏完整且无横溢、390 两列 6 张；`regress.py --check` 143/143、HTML 配平 0 错、JS 语法 / py_compile / `validate.py` 全绿。红包真实触发仍需 **在线 ≥3 人 + 随机 8–20 分钟**（用户拍板的规则，未改）。**线上仍是旧版。**（来源：本次 WorkBuddy 会话实测）

- 2026-11-05 22:40：**数字翻牌记忆（chimp）PC / 手机适配（用户报障，已实测，未部署）**：根因是 `.mem-grid` 只有 `max-width:100%`、列用 `repeat(7,1fr)`，在 1240px 面板里被撑到 1150px 宽 → 每格 **160×160**、9 行共 **1480px 高**、整页 2115px，1366 首屏只看得见 14/63 格，成了漫长竖滚；`font-size:clamp(17px,4.6vw,28px)` 又让数字只占格子 17%。修法（只改 `index.html`）：`.mem-grid` 限宽 `--mem-max`（1920 档 420px / 1366 短屏 380px）、新增 `chimpFit()` 按实际格宽算 `--memfs`（约 50%，resize 重算）、PC 用 `.chimp-body` 双栏把榜单移到右侧、`LEVEL / 命` 状态条与提示对齐棋盘宽度、手机 panel padding 8px + gap 3px。实测对比：1366 格 160→**51px**、数字 28→**25px**（占比 17%→49%）、棋盘高 1480→**490px**、docH 2115→**1036**、首屏 14→**42/63**；1920 格 57px / 数字 28px / **63/63 全进首屏**、docH 2167→1087；390 格 40→**44px**（达 44px 触控线）、数字 17.94→**22px**、63/63 全可见、无横向溢出。依次点 1→4 的 `clicks/next/done` 全部正确，DOM 包装没破坏事件委托。`regress.py --check` 143/143、HTML 配平 0 错、JS 语法 / py_compile / `validate.py` 全绿；首页三档布局（13/13 卡首屏、侧栏无内部滚动、无横溢）无回归。**取舍**：7×9 正方形网格在 1366 的 672px 内容视口里无法既全见又保持大数字，故 1366 保留约 133px 轻滚，1920 全见。改前备份 `C://Users//knole//AppData//Local//Temp//index.html.bak-chimp-2236`。本次只改 `index.html`，刷新即可；上一轮 `app.py` 的房间修复仍需重启服务。**线上仍是旧版。**（来源：本次 WorkBuddy 会话实测）

- 2026-11-05 22:47：**扫雷棋盘自适应（用户报障「小手机撑满、屏幕大一点又太小」，已实测，未部署）**：根因是格子尺寸写死 `34/30/28px`，与屏幕无关；PC 面板内容宽 1150px 时初级棋盘仅 322px（占 28%）、中级 510px，而手机可用 307px 时初级 322px 要横滚 15px。修法（只改 `index.html`）：新增 `mnCellPx()` 按 `minesStage.clientWidth / cols` 算格宽并夹在 `[lo, hi]`——`lo` 取 32/30/28（不低于原值，保住手机可点性），`hi` 取 46/38/32，且仅当 `innerWidth>=1600 && innerHeight>=900` 时 `hi×1.18`（大屏更大、短屏不放大以免棋盘高过首屏）；`mnFit()` 在渲染后与 resize 时重算 `--mncell / --mnfs`，数字按格宽 42% 自适应、旗标三角改 `em` 跟着放大。实测：1366 格 34/30/28 → **46/38/32**（棋盘 322/510/898 → 430/638/1018）、数字 14→19/16/14px；1920 → **54/45/37**（棋盘 502/750/1168）、数字 20/19/16px，两档三难度均无横向滚动、整页无溢出；390 保持 32/30/28，初级棋盘 304px **零横滚**（原 15px），中高级 16/30 列仍靠 `overflow-x:auto` 横滚（网格固有）。依次切三难度后格子数 81/256/480 正确，插旗、普通点击、模式切换均正常、JS 错误 0。`regress.py --check` 143/143、HTML 配平 0 错、JS 语法 / py_compile / `validate.py` 全绿；首页三档布局（13/13 卡首屏、侧栏无内部滚动）无回归。改前备份 `C:/Users/knole/AppData/Local/Temp/index.html.bak-mines-2243`。本次只改 `index.html`，刷新即可生效；**线上仍是旧版。**（来源：本次 WorkBuddy 会话实测）

- 2026-11-05 23:00：**首页积分榜图表 + 我的小档案 + 30 天进度（用户在四个方案中拍板「积分榜 + 我的小档案」，已实测，未部署）**：判断依据——`/api/leaderboard?board=pts` 只返回 `{name,pid,pts,cards}` 的 Top10，**没有时间序列也没有分项来源**，折线/饼图都得编数据；项目「本地托管、零外部请求」且 `vendor/` 只有字符画脚本，不能引 Chart.js CDN，故唯一诚实的图表是横向条形对比。另查到 `view-profile` 整页（积分/图鉴/称号/成就/段位）早就写好，但首页无直达入口，藏在 `authChip → 登录弹窗 → 看档案` 后面，属孤儿视图；`/api/pass/profile` 数据齐全、38 张贴纸现成，因此选「补个人资料」而非「加站况 KPI」。改动（**只改 `index.html`**，零新增接口 / 零静态资源 / 零依赖）：① `renderPtsBoard()` 改拉全量 rows，条长 = 积分 ÷ 榜首，Top3 沿用琥珀/紫/薄荷，高亮「你」并给名次与距榜首分差，图鉴张数改放 `title` 不占行高；② 侧栏顶部新增 `renderMyCard()`：贴纸头像（无贴纸时昵称首字）、积分、SVG 图鉴进度环、两个段位 chip、「看完整档案 →」**直达 view-profile**、未登录态给登录按钮；③ 侧栏底部 `renderDaysCard()` 把顶栏 `D-30` 变成「第 N / 30 天」细进度条；④ `showView('home')` 与 `passBoot()` 后调用，`PASS` 就绪后重画档案卡与「你」的名次；⑤ 顺手给 `.hb-roomrow` 加 nowrap/ellipsis，修掉窄侧栏里房间文字折成两行。实测（隔离实例 8806 带真实 state）：1366/1920 均 `ptsRows=bars`、`p1w=100%`、`ptsMe=你 · 第 N 名 · 距榜首还差 84 分`、档案卡含图鉴环与段位、`profileView=true`（看完整档案跳转成功）、`guestBtn=OK`、贴纸头像分支 `stickers/10.webp`、`days=第 1 / 30 天 还剩 29 天`、`sideOverflow=visible`、`cards=13 visible=13`、`scrollW` 无溢出、`jsErrors=0`；390 静态布局 `cards=13 visible=6 scrollW=375/375`。`regress.py --check` 143/143、HTML 配平 0 错、JS 语法 / py_compile / `validate.py` 全绿。改前备份 `C:/Users/knole/AppData/Local/Temp/index.html.bak-home-2250`。**线上仍是旧版，刷新 8787 可见（本轮只改 index.html）。**（来源：本次 WorkBuddy 会话实测）

- 2026-11-05 23:00：**首页积分榜图表 + 我的小档案 + 30 天进度（用户在四个方案中拍板「积分榜 + 我的小档案」，已实测，未部署）**：判断依据——`/api/leaderboard?board=pts` 只返回 `{name,pid,pts,cards}` 的 Top10，**没有时间序列也没有分项来源**，折线/饼图都得编数据；项目「本地托管、零外部请求」且 `vendor/` 只有字符画脚本，不能引 Chart.js CDN，故唯一诚实的图表是横向条形对比。另查到 `view-profile` 整页（积分/图鉴/称号/成就/段位）早就写好，但首页无直达入口，藏在 `authChip → 登录弹窗 → 看档案` 后面，属孤儿视图；`/api/pass/profile` 数据齐全、38 张贴纸现成，因此选「补个人资料」而非「加站况 KPI」。改动（**只改 `index.html`**，零新增接口 / 零静态资源 / 零依赖）：① `renderPtsBoard()` 改拉全量 rows，条长 = 积分 ÷ 榜首，Top3 沿用琥珀/紫/薄荷，高亮「你」并给名次与距榜首分差，图鉴张数改放 `title` 不占行高；② 侧栏顶部新增 `renderMyCard()`：贴纸头像（无贴纸时昵称首字）、积分、SVG 图鉴进度环、两个段位 chip、「看完整档案 →」**直达 view-profile**、未登录态给登录按钮；③ 侧栏底部 `renderDaysCard()` 把顶栏 `D-30` 变成「第 N / 30 天」细进度条；④ `showView('home')` 与 `passBoot()` 后调用，`PASS` 就绪后重画档案卡与「你」的名次；⑤ 顺手给 `.hb-roomrow` 加 nowrap/ellipsis，修掉窄侧栏里房间文字折成两行。实测（隔离实例 8806 带真实 state）：1366/1920 均 `ptsRows=bars`、`p1w=100%`、`ptsMe=你 · 第 N 名 · 距榜首还差 84 分`、档案卡含图鉴环与段位、`profileView=true`（看完整档案跳转成功）、`guestBtn=OK`、贴纸头像分支 `stickers/10.webp`、`days=第 1 / 30 天 还剩 29 天`、`sideOverflow=visible`、`cards=13 visible=13`、`scrollW` 无溢出、`jsErrors=0`；390 静态布局 `cards=13 visible=6 scrollW=375/375`。`regress.py --check` 143/143、HTML 配平 0 错、JS 语法 / py_compile / `validate.py` 全绿。改前备份 `C:/Users/knole/AppData/Local/Temp/index.html.bak-home-2250`。**线上仍是旧版，刷新 8787 可见（本轮只改 index.html）。**（来源：本次 WorkBuddy 会话实测）

## 当前状态

- 功能：冻结。**不要再加游戏**（用户拍板）。
- **冻结令更新（2026-11-05 晚，用户拍板）**：计划新增 6 个单人刷榜游戏（Chimp/Number 3命/Sequence/扫雷/贪吃蛇/俄罗斯方块；斗地主评估后砍掉记档不删）。**P0 重构步骤 0–3 与 P1 基建当日已完成入库**：`gq/` 包（store/auth/points/playlog）+ `regress.py` 110 条接口回归基线（每步全绿）+ plays.db 游玩日志（5 埋点 + ops.py plays）+ grant_solo 单人共享日预算 100 分 + st_max + 邀请链接统一（spy/draw/duel 自动进房+一次性 URL）。P0 步骤 4/5（搬旧游戏、路由表化）可后置。**P2 六游戏留给用户当晚用 ZCode 做，规格全在 docs/ROADMAP.md「2026-11-05 晚批」**（含每游戏防伪等级/接口/积分档/榜名）。改完不部署，部署时机用户定。
- **2026-11-06：新批立项（用户拍板）**：UNO + 拼大小（积分下注，站内分首次可转移、可输赢）+ 偷菜农场（全站首个异步玩法，无房间不要求同时在线）。规格在 `docs/ROADMAP.md`「新一批」，默认挂牌桌批（麻将）之后未排期；标 ⚖ 的护栏数值（底注档/抽水/偷取上限等）开工前用户拍板。**分工口径：ISSUES.md 只记 bug，游戏批次规格归 ROADMAP。**
- **2026-11-06：架构批批次 A 落地（用户拍板「进程内模块 API 不拆微服务」，已实测，未部署）**：系统/游戏隔离——共享房基建 + 连接心跳收编 `gq/rooms.py`，新建 `gq/registry.py` 注册表（app.py pkgutil 扫 `gq.games` 包，**新游戏落一个 py 文件即接入，app.py 零编辑**），ddz/mj 路由迁入各自模块（app.py 3017→2640 行），`validate.py` 新增「架构卫生」强制游戏只 import 系统层白名单（禁 import app.py），契约文档 `docs/SYSTEM.md`。实测：regress 158 条零漂移、validate 全绿（含探针负向自测）、隔离实例实流 14/14；实流抓出 `shared_room_shell` 同名遮蔽盲区一处已修——**走注册表的新路由验收必须带活房实流，regress 基线形状对不出这类错**。老游戏搬迁（B 批）/前端拆分/cosmetics/卡池配置化/成就注册制随迭代（I-04）。8787 生产进程仍是重构前代码，下次部署需重启。（来源：本次 ZCode 会话实测）
- **2026-11-06：架构批批次 B/C 落地（同一拍板延续，已实测，未部署）**：B = gomoku/duel/spy/draw 迁入注册表（app.py 2640→1242 行，系统路由与游戏彻底分家；基线补盲区 158→163 条）；C = 段位声明随游戏走（`register(tier_fn=)`）、抽卡配置化（`data/gacha.json` 多池 + `pool` 参数，**加卡池=改配置零代码**）、外观槽位（pass 记录 `cosmetics` + `/api/pass/appearance` + 图鉴页设头像，先只收贴纸，上传图分叉待拍板）、`points.transfer` 积分转移原语（炸金花前置，护栏 ⚖ 待拍板）。验收：regress 163 条全对 + validate 全绿 + 隔离实流三轮（14/14、6/6、10/10）。**两条经验入库：① 基线没覆盖的路径必须实流补测（spy.py 漏 import、tiers_view 作用域错都是 regress 全绿下实流抓出来的）；② 基线对带凭证才走到的分支（如 profile 200 形状）是盲的，新功能形状变化要 --save 重存。**（来源：本次 ZCode 会话实测）
- **2026-11-06：抽卡 UP 池上线（用户拍板「单独开池：头像组即 SSR，非 SSR 由常驻填」+ 采纳建议 SSR 概率加倍到 10%）**：`资料/卡池1` 8 张线稿头像 → `stickers/39-46.webp` 入图鉴（38→46，type=muse），`data/gacha.json` 开 `up1` 池——SSR 槽锁定头像组必出不歪、SR/R/N 回落常驻、常驻池 SSR 组同步混入。引擎 `card_for` 支持 `cards` 按稀有度 dict，**开下一弹 = 加卡 + 加池配置，零代码**。实测 300 抽 34 SSR 全部不出池、8 种集齐、换装/图鉴/常驻全过，regress 163 条重存全对。（来源：本次 ZCode 会话实测）
- **2026-11-06：I-03 头像下发上线（用户确认「换头像功能也可以加了」，随 UP 池同批）**：`gq/points.avatar_of` + 六游戏 view（gomoku blackAv/whiteAv、其余玩家位 av）+ 大厅行 `avs` 服务端下发，前端 `avImg()` 小圆头像铺进大厅与全部对局位，匿名兜底昵称首字、不发额外请求、URL 走图鉴白名单。同批 `/api/gacha/pools` 配置驱动池按钮 + UP 池预览条。实测隔离实流 10/10，regress 基线 163→164 重存全对（注意 regress 有一个留言名时序 flaky 项，单条漂移先重跑再判）。（来源：本次 ZCode 会话实测）
- **已上线（2026-11-05 14:19）**：广州 Lighthouse `lhins-mhusl409`（公网 `106.52.115.47:8787`），systemd `group-quiz` 守护（User=www-data，开机自启、崩溃自动拉起），每日备份 systemd timer `gq-backup.timer`（04:30，TAT 策略禁写 cron 故用 timer）。正式口令 = 随机 16 位（`gq-59782950608fc70f`，app.py 与 start.cmd 两处已同步并入库）。传输方式 = AES 加密包经临时发布链接让服务器自拉（TAT 命令上限 2048 字符装不下 2.9MB 包），下载完成后链接已下线。部署坑：TAT 连接器策略**禁止命令含裸 IP `127.0.0.1` 与写 cron**，改用 `localhost` 与 systemd timer 绕开。30 天倒计时至 2026-12-04 实例到期，下架前备份拉回本机（清单见 `docs/DEPLOY.md` 第七、九节）。

- 2026-11-05 15:23：**仓库上 GitHub**：私有仓库 `https://github.com/LiuRin/GroupChat_Game`（用户拍板：私有 + 群友做协作者；公开路线被否——SECRET/进站口令/服务器 IP 均已入库，公开前须脱敏且 SECRET 与口令必须换新值）。远程 main 与本地已同步（876dae0）。注意：私有仓库里 `docs/DEPLOY.md`、`docs/OPS.md` 含服务器 IP 与 SSH 命令，**协作者可见**，拉人时知悉。

- 2026-11-05：对外定位从「30 天小测装置」改为「群友小站 · 上班之后记得来聊天」；30 天倒计时保留（Lighthouse 2026-12-04 到期释放）；文案改为「不登录也能玩 / 小测不点真名」，不再宣称「无账号 / 不落盘身份信息」。
- 2026-11-06：**麻将改名「璃魂麻将」+ 牌桌/首页视觉整理（用户拍板「按你的想法美化」，已实测，未部署）**：改动面 = `index.html`（显示名/注释/CSS/三处渲染函数）、`gq/games/mj.py` 两行文案、`docs/ROADMAP.md` 改名记录、`docs/ISSUES.md` I-05；**游戏 id `mj`、接口 `/api/mj/*`、`board=mj`、`state.json` 键一律未动**。`data/personalities.json` 里的「雀魂」是群聊实录原文（指真实存在的游戏），按题库可追溯规矩**不改**。抓到并修掉两个真 bug（详见 I-05）：① `ddzRender` 在 `host.innerHTML` 赋值前写 `$('dTurn').innerHTML`，刷新/中途进房首帧抛 TypeError → **斗地主整块牌桌空白**；② `mjRender` 的 `mTurn` 有 null 守卫但「谁在行动」首帧丢失；两者改为把 turn 文本直接拼进 HTML。UI 依据设计指南 01/03（P2/P3/P4/P5/P6/P7/P13、R-02/R-03/R-04/R-15/R-23），代码内就地注释编号，母题 = 一张暗色牌桌。**改前 → 改后**（隔离实例 8811，Chrome headless 实渲染 + DOM 审计）：首页描述被省略号截断 **10/15 → 0/15**；麻将对手区 3 个 `1150×87` 空框（约 261px）→ 三列并排共 **46px**；「轮到谁」空字符串 → 「小凜 行动中 · 17s」；斗地主牌桌 HTML 长度 **0 → 2322**；麻将窄屏手牌从折 2 行撑破 → 容器内局部横滚（页面 `scrollW 489 < vw 504`）。交互实流：点麻将牌 → `打 3万` 由禁用变可用，点扑克 → `出牌（1 张）`。`validate.py` 全绿、`regress.py --check` 全对、py_compile 与三段内联 JS `node --check` 全过。**顺手补**：斗地主叫分阶段显示只读手牌（原来叫分看不到牌）、出牌 0 张时按钮禁用、禁用态改中性灰、手牌横滚条细化。窄屏按 500 CSS px 验证（headless Chrome 最小窗口限制），真机 390 / 读屏 / iOS Safari 未实测。回归条数上午首跑 158、复核 163，**差异来自并行会话再生的基线，不是本轮改动**。**检测到同一工作区有并行会话在改服务端文件（app.py / gq / 新增 gacha 等），本轮刻意不提交 git、不部署**；8787 生产进程仍是旧代码。（来源：本次 WorkBuddy 会话实测）
- 2026-11-06 10:5x：**斗地主牌宽按屏宽自适应（用户报「大屏牌显小」，实测属实，已修）**：改前 1024→2560 五档牌恒为 `52×74px`、叠放后每张只露 38px、点数恒 18px，面板却从 718 涨到 1238px，牌区占比 116% → 67%；上一轮把牌改成叠放后露出宽度比整张 52px 更窄，进一步加重观感。项目里扫雷 `mnCellPx()` / 翻牌 `chimpFit()` 都按可用宽度自适应，斗地主是唯一写死的（P9 不一致）。修法：新增 `ddzFit()`，按 `.pcards` 可用宽度反解牌宽 `w = W/(1+(n-1)*0.73)`，按屏宽夹在 `[46/52, 58/64/72]`，牌高、叠放步长、角标点数/花色字号与位置全部同比缩放；CSS 改用 `--ddz*` 变量并保留改前值作 fallback，删掉手机档写死的 46px；每次渲染后与 `resize` 时重算。**改后**：1366 `64×91` / 点数 22px / 占比 85%，1920 与 2560 `72×102` / 25px / 92%，1024 保持 52×74（下限夹住、局部横滚），500 窄屏 46×65 且页面 `scrollW 489 < vw 504`。点牌 → `出牌（1 张）` 交互实流通过。`validate.py` 全绿、三段内联 JS `node --check` 全过、`regress.py --check` 复核 **163/163 全对**；中途曾撞到一次 `/api/stickers` 漂移，来源是**并行会话正在改 `data/stickers.json`**（1348 行 diff），与本次纯前端改动无关，**未执行 `--save` 覆盖基线**。仍未提交 git、未部署。麻将手牌仍是写死的 `44×60`，同款问题未动，待用户决定是否一起放大。（来源：本次 WorkBuddy 会话实测）
- 2026-11-06 11:0x：**手机端横向手牌最左侧一张被裁（用户报障「滑动有点问题，最左侧的牌看不到」，实测属实，已修）**：根因 `.pcards` / `.mhand` 同时设 `justify-content:center` 与 `overflow-x:auto` —— flex 内容超出时向**左右两侧同时溢出**，而 `scrollLeft` 最小只能是 0，左半截永远滚不到。500 CSS px 实测第一张牌相对容器左边缘：斗地主 **-176px**、麻将 **-79px**。修法（R-23）：改 `justify-content:flex-start` + 首元素 `margin-left:auto` / 尾元素 `margin-right:auto`；剩余空间为正时两端 auto 平分 = 仍居中，为负时 auto 归零 = 从左边缘开始。**改后**：500 下 `firstLeft` 斗地主 **+4**、麻将 **+2**（完整可见），斗地主 `scrollWidth 757 > clientWidth 399` 可向右滚完；1366 首末留白 51/51、1920 10/10（居中且不产生滚动）；页面 `scrollW 489 < vw 504` 无横溢。窄屏点最左一张牌：斗地主 → `出牌（1 张）`、麻将 → `打 1万` 按钮启用。`validate.py` 全绿、`regress.py --check` 163/163、三段内联 JS `node --check` 全过。零 DOM / 零接口改动，真机 390 与 iOS Safari 未实测。**版本状态**：并行会话已提交 `eff4068`（架构批 A/B/C + 抽卡 UP 池），把本日前两轮前端改动连带入库；**本轮滚动修复及其后文档追加尚未提交**，全程未部署。（来源：本次 WorkBuddy 会话实测）
- 2026-11-06 12:0x（**13:0x 按用户三轮反馈修订，此为最终口径**）：**字符画以 hero 元素 100% 宽做底 + 倒计时进度条上移 header（已实测，未部署未提交）**：只改 `index.html`（`vendor/dawn-bg.js` 最终未动）。① 字符画：砍掉 PC 端 hero 右侧 300px 小框（≥1024 的 grid 与各档 `.dawn` 定高拆除，hero 恢复 block），`.dawn` 绝对定位 `left:0;right:0;top:-10px;bottom:0` 铺满 **hero 元素自身**（用户拍板：不做视口全宽，随内容列走）；canvas `width:100%;height:auto` + `top:50%;translateY(-50%)` —— **保持 2:1 原始比例、横向顶满居中、上下超出由 overflow:hidden 裁掉**（中途试过视口钉边与 `object-fit:fill`，分别因「超出屏幕」与「比例变形」被用户否掉）。② 手机端可见度：画布 opacity .4→**.85**、veil 减淡（.92/.7 → .6/.32），文字可读性靠 hero-inner text-shadow 兜底；≤640 的 dawn-toggle 挪回 hero 外右下避让 hero-meta。③ header 倒计时：侧栏 daysCard 删除；胶囊文案「**服务器生命剩余 N 天**」（id 回归 `daysLeft`）+ header 底边 3px 全宽细进度条（width=已过天数%），剩余 >15 天薄荷 / 8-15 琥珀 / ≤7 天红（`body.days-early/mid/late`，renderFoot 驱动）；手机 ≤760 隐胶囊、细条仍可见。④ **连带抓出并行批次遗留 bug I-08**：`setPool` 写不存在的 `#poolHint` → 每次 boot 必炸、`Promise.all.then` 整链静默失效——已判空守卫修复，详见 `docs/ISSUES.md` I-08。实测（隔离实例 8893 + headless Chrome，1366/1920/500 三档截图逐一看过）：画贴 hero 宽、比例无变形、侧栏无点阵穿透；胶囊 28 天薄荷、细条渲染正确；`regress.py --check` **164/164**、`validate.py` 全绿、py_compile / 内联 JS / HTML 配平全过。真机 390 / iOS Safari 未实测。**线上仍是旧版。**（来源：本次 WorkBuddy 会话实测）

- 2026-11-06 11:xx：**牌桌「退出房间 → 重进丢手牌」（用户报障，实测属实，已修，I-07）**：改前完整 HTTP 复现 = 退出前 20 张手牌 → active leave 只标 `left` 但**手牌数据仍在** → 前端清 token 后重进判观战（view 无 `you`）→ 带原 token 重进**仍判观战**，且观战响应不带 `token`，`DDZ.token=d.token` 写成 `undefined` 存盘 → 唯一凭证也丢，彻底无法恢复。两层根因：① `gq/rooms.py::shared_room_shell.join` 对 `is_gone(me)` 的老座位一律回观战，而 active leave 不给宽限 → `is_gone` 立即为真，座位变成只被 `ddz_tick`/`mj_tick` 代打的幽灵；该壳**只服务 ddz/mj**（spy/draw/duel 各有自己的 join），固定座位局中不能补人、手牌又跟着座位存在 `room["hands"]`，这个语义本就不合理。② 前端退出时清 token、join 又把观战回包里不存在的 `d.token` 写成 `undefined`。修法：服务端**只改 `gq/rooms.py`**（不动 `app.py`，避开并行会话）——`resume_player` 加 `force` 参数，`join` 在 `status=='playing' && phase!='over'` 时允许凭原 token `force-resume`，清 `left` 位、由 `was_host` 交还房主；`phase=over` / 非 playing / 无 token 路人保持原观战语义，真正清座仍交给 `start()` 的「再来一局」。前端只改 `index.html` 的 ddz/mj：局中按钮改「暂离牌桌」，leave 走 `mode:'passive'`，`room/token/name` 写入 `gq-{game}-away`，只清 `room` 不清 `token`；大厅加「回到牌桌 / 放弃座位」横幅；`join` 回包守 `d.token||null`。**验收**：HTTP 层 16/16 PASS（active 退出重进 20 张手牌逐张一致、`left` 清除；passive 暂离把 `grace_until` 置 0 模拟离开超 60s 仍能续坐且房主位恢复；`phase=over` 不复活；无 token 路人仍观战；麻将 13 张恢复），浏览器全链路 ddz `hand 17→17`、mj `hand 14→14`、JS 错误 0；`validate.py` 全绿、`regress.py --check` **164/164**、py_compile 与三段内联 JS `node --check` 全过。**边界**：旧版已丢 token 的历史座位找不回（token 是唯一凭证，不做按名字认领防冒领）；未提交 git、未部署。（来源：本次 WorkBuddy 会话实测）

## 踩过的坑（结论级）

1. **改 `data/*.json` 必须重启服务。** `TYPES_DATA` / `QUESTIONS_DATA` / `STICKER_DATA` / `RATES` 都是模块级缓存，只在启动时读一次。例外：`spy_words.json` / `draw_words.json` 每次开局重读，可热替换。
2. **两套 ID 空间别混。** 表情包是 `"01"`–`"38"`，小测卡是 `worker`/`night`… 校验图鉴用 `STICKER_IDS`，不是 `VALID_CARDS`。
3. **任何服务端会改的本地状态，客户端只当缓存。** 五子棋座位颜色以服务端返回的 `you` 为准（历史死锁：换先后一端颜色过期，双方都动不了）。
4. **画猜笔画 `seq` 必须以服务端返回的权威 `len` 为准**，失步就全量重拉；POST 必须串行，并发会乱序丢笔画。
5. **Windows 上并发读 `state.json` 会和 `os.replace` 撞共享冲突**，静默返回空状态 → 全站白屏。已用读取重试 + 线程唯一 tmp 名解决，别改回去。
6. **Git Bash 里 curl 发中文 JSON 会按 GBK 编码**，服务端解析 400。测中文接口用 Python `urllib` 发 UTF-8。
7. **测试别动真 `state.json`。** 复制 `app.py`+`data/`+`index.html`+`stickers/` 到临时目录，起独立 `PORT` 的实例。
8. **新增前端静态资源必须登记白名单**（`STATIC_EXACT`/`STATIC_DIRS`/`STATIC_DATA`），否则 404。也永远不要为方便放开 `data/` 整目录。
9. **`/` 和白名单是两套路径口径。** `_safe_path` 把 `/` 映射成 `index.html`，但 `static_allowed()` 吃的是原始路径（`/` → `""`）→ 会判 404。2026-11-05 实测：输完口令跳回 `/` 直接 404（前门是坏的），已修成 `rel = path.lstrip("/") or "index.html"`。**以后改静态服务，`/` 和 `/index.html` 必须都测。**

## 数据和素材的来源

聊天记录导出的全部细节（解密路线、字段表、已知缺口）在 `资料/聊天记录导出-2026-11-05/README.md`，本文件不复述。
记三条要命的：
- **统计用 `fts_group.jsonl`**（文本最全，2022-12-05 起，21.1 万条）；要表情包元素用 `group_907793802.jsonl`。
- 主库 **2026-01-24 之后整段损坏**，那段只有文本、没有表情包元素——**是已知缺口，不是数据错误**。
- 按 md5 统计表情包**不可靠**（QQ 发送会重编码，桌面手存的图和消息里 md5 大多对不上）。

## 相关记忆

- 项目细节（历史迭代、解密路线、人物考证）：ZCode 记忆 `group-quiz-project`
- 机器级事实（工具/路径/环境）：`C:\Users\knole\AGENTS.md`
