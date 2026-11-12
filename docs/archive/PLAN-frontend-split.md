# PLAN · 前端拆分（index.html → 扁平 ESM）

> 2026-11-06 由外部方案修订后落地施工。原方案体检数字有虚报，本文以实测为准并记录偏差。
> 原则：strangler 分步，每步可独立上线、可回滚；原生 ESM、零构建、扁平目录。

## 修正后的体检数字（2026-11-06 实测，HEAD=ab28c7d 前版本）

| 项 | 原方案声称 | 实测 |
|---|---|---|
| index.html 行数 | 4,669 | 4,741（提交后） |
| 裸 fetch | 47 | 30（其中 3 处已是 api() 形状辅助函数） |
| esc( 调用 | 188 | 157 |
| setInterval | 7 | 10 |
| 顶层全局 | ~25 | 35 |
| innerHTML | 104 | 104 ✓ |
| HTML 内联 onclick | 0 | 0 ✓（.onclick 赋值 77 处） |
| gjson 位置 | L4462 | ✓（gate-aware，2026-11-05 白屏修复热区） |

**原方案编造的一处**：所谓「`/assets/*` immutable 缓存分支」不存在——本项目全站统一 `Cache-Control: no-store`（app.py `_send()`），无 assets 目录。缓存方面零工作、零风险。

## 与原方案的偏差（已实施）

1. **showView 不进 core.js**：它写 `view` 状态变量且依赖 6 个游戏 stop-poll + 十几个渲染函数，塞进 core.js 会造成 boot↔core 循环依赖 + ESM 只读绑定写不进去。留在 boot.js 当路由，后续随 store.js 处理。
2. **步 0 改为「整体搬运」**：两个内联 script 块逐字合并进 js/boot.js（单 module），而不是建空壳——因为内联经典脚本无法 import 模块导出，必须先把全部代码搬进模块作用域，后续拆分才有立足点。
3. **http.js 范围收窄**：只收 KINV 存取/自愈 + gjson + apiPost（POST 公共形状）。GET 的 404→gone 语义（roomPollSafe/gFetchState）属业务层，不收。原方案「一个 api() 吃掉所有请求」会改变各调用点不同的错误处理行为，不符合 strangler 原则。

## 进度

| 步 | 内容 | 状态 | 验证 |
|---|---|---|---|
| 0 | app.py 白名单加 `js`（L61 一行）；内联 JS（主块 L1233-4718 + UI 增强块 L4721-4738）逐字迁入 js/boot.js；index.html 4,741→1,234 行 | ✅ 完成 | /js/boot.js 200+正确 MIME、/state.json 与 /app.py 404、/ 与 /index.html 均 200、无 cookie 均 401、15 卡点击零异常、regress 164/164 |
| 1 | js/core.js：`$`/`esc`/`pad`/`toast`/`toastPts` 迁出 + 新增 `tpl`（插值默认转义）/`raw`（显式逃生口） | ✅ 完成 | 首屏零异常、15 卡零异常 |
| 2 | js/http.js：KINV 存取与自愈（`setKinv`/`getKinv`/`healGateCode`）、gjson、apiPost；boot.js 14 处 POST 全部走 apiPost，0 处裸 POST fetch 残留 | ✅ 完成 | 真实 UI 驱动：留言「已送达」+ 服务端落库、点赞 POST 发出、/api/pass/boot、/api/pass/profile、/api/message、/api/message/like 全部经 apiPost；15 卡零异常；regress 164/164；validate 全绿 |
| 3 | store.js：28 个跨模块共享状态收编 `S` 对象（acorn AST 级限定替换 415 处；chimpBoard 参数遮蔽改名；游戏私有状态对象不动） | ✅ 完成 | node --check；15 MODULES 零异常；15 卡零错误；留言/点赞实测；**codemod 二次反跑零残留**；regress 164/164 |
| 4 | ~~poll.js 工厂~~ → **收缩为 visibilitychange 回前台立即拉取**（查证：六处房间轮询早已各自带 `document.hidden` 守卫，切后台零流量，工厂无收益反增冲突面） | ✅ 完成 | 真实 UI 建房后 dispatch visibilitychange → /api/gomoku/state 立即发出；15 卡零异常；regress 164/164 |
| 5 | 按游戏逐个抽文件 | **转为 bug 驱动**（2026-11-06 用户拍板）：不整批迁移；**修某游戏 bug 时该游戏若未拆分，先按第五节流水线拆分再修**。守则见 ARCHITECTURE.md 第五节。**已拆：room.js（共享房壳）→ mj.js（I-22 触发）→ ddz.js（I-13 触发）**，boot.js 3482→2819；剩余 games 待各自的 bug/需求触发 | 每个游戏完整一局 |
| 6 | features：feed/quiz/board/gacha/profile | ⬜ 同上，bug 驱动 | 对应链路 |
| 7 | index.html 只剩 shell；评估 CSS 是否拆 | ⬜ 游戏拆完自然达成；CSS 维持不拆 | |

## 候选批（待用户拍板，未排期）

- **前端并行就绪批**（2026-11-06 外部复审提出）：`js/games/` 前端自注册（对标后端 registry，新游戏前端 = 一个新文件 + index.html 空容器）+ CSS 从 index.html 外置到 `css/*.css`（白名单加 `css`）。做完后「并行加游戏前端」变绿。代价：又是一轮公共面改造（boot.js/index.html），且 CSS 外置与「CSS 不动」原则冲突，需单独评估级联风险。
- ~~**STATE 环境变量 + 启动锁**~~ ✅ **2026-11-06 用户拍板后当日落地**：`GQ_STATE=<路径>` 换 state + OS 文件锁防同 state 双实例写（`gq/store.py` `acquire_state_lock`，msvcrt/fcntl 双平台，进程死内核自动释放）。实测：A 写自定义 state（真 state 零污染）/ B 同 state 被拒 / A 停后 C 接管；regress 164/164 + validate 全绿。

## 已验证的坑（后续步骤必读）

1. **部署顺序**：no-store 下先上新 index.html 而 app.py 白名单没生效 → `/js/boot.js` 404 → **整站白屏**。必须先重启服务再上 index.html，或同批完成。
2. **验收必须覆盖直接绑定**：卡片切换走的是 document 级事件委托（`[data-go]`），委托活着不代表 `.onclick=` 绑定活着。15 卡点击全过 ≠ 绑定正常。要看 `btnHasHandler` 这类属性级探针。
3. **隔离实例同步 js/ 必须无条件 `cp js/*.js`**：2026-11-06 实踩——`&&` 链在前置语法检查失败时中断，http.js 没拷进隔离实例，boot.js import 404、整个模块静默不执行（表现 = 所有直接绑定消失、modCount 停在静态文本「13 MODULES」、零 JS 异常）。排查耗了一小时；特征记牢：**模块加载失败是 console 404，不是 exception**。
4. **vendored mahjong/ 也要拷进隔离实例**（mj.py import），漏了起不来。
5. **行尾不统一，别按「整个项目都是 CRLF」办事**：2026-11-06 22:1x 实测 `git show HEAD:` 逐文件数——`app.py` / `js/*.js` / `index.html` 全是 **LF**，只有 `PROJECT-BRIEF.md` 是 **CRLF**。本条原文写的「app.py 是 CRLF」是 11-05 的旧事实，已作废。真踩到的形态：用脚本整文件重写 `PROJECT-BRIEF.md` 会把 CRLF 刷成 LF，git 里变成 127 行假 diff（当场用 `python -c "print(open(f,'rb').read().count(b'\r\n'))"` 核对，改回 CRLF 后 diff 回到 4 增 2 删）。要么用单行替换式编辑，要么重写后按原行尾回写。
6. `bodyChildren` 差异勿慌：toast 的 #toastWrap 是动态节点，时机不同数量不同。
7. **module 作用域后 console 摸不到 G/S**：CDP 探针无法直接设模块内状态，验证要走真实 UI（如建房先填 `#gName`，`gCreate` 空名会静默 return）。
8. **codemod 类工具的 Property 分支必须「跳过键就不 walk 键」**——首版只计数没 return，把 6 处对象字面量的 `view:` 键误改（node --check 立刻抓到，git 恢复重跑，零损失）。
9. **拆出去的验收必须跑到该游戏的终局分支**（通关 / 失败 / 结算各一次），只看首屏渲染查不出漏带符号。2026-11-06 22:1x 实踩：步 5 迁 `mines.js` 时漏了 `ptsSet`（当时只在 boot.js 里定义），通关分支 `ReferenceError`——**首屏、点击、开格全正常**，只有赢的那一刻才炸（I-30）。审计口径已备好，一条命令跑七个文件：拿 boot 顶层 `function`/`var` 名清单 − core 导出 − 本文件本地定义 − 本文件 import − 浏览器全局，再在源码里找 `名字(` 的调用，命中即漏带。
10. **`roomPost` 会把成功回调里的代码异常伪装成网络故障**：它的形状是 `.then(... cb(null,d) ...).catch(... cb('连不上了，稍后再试'))` 同一条链，cb 内部抛错就顺着落进 `.catch`；叠上 `mnClickReq` 的 `/连不上/` 自动重试，一次通关变成两次 POST + 一条假故障提示。改造建议（未做）：`.catch` 里区分 `TypeError/ReferenceError` 与 fetch 失败，前者 `console.error` 留痕别转成用户文案。抓法：拦 `fetch` 数请求次数（`window.__calls`），成功与「网络故障」同时出现即为此症。

## 冒烟清单（每步必跑）

- HTTP：`/js/*.js` 200 + application/javascript；`/state.json`、`/app.py`、`/gq/*` 404；无 cookie 全 401；`/` 与 `/index.html` 都 200
- 浏览器：首屏 modCount=15、daysLeft 有值、console 零异常零错误；15 卡逐张点击视图切换正确；**composerSend.onclick 存在**（绑定探针）；留言发送「已送达」且服务端落库
- 命令：`py_compile`、`validate.py` 全绿、`regress.py --check` 164/164

## 部署注意（未来上线这批时）

- app.py（白名单）+ js/ + index.html 同批部署，**先重启服务再让 index.html 被拿到**（no-store 立即生效，无灰度窗口）
- 8787 生产进程需 systemd restart group-quiz
