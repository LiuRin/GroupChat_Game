# 模拟炒股2（Node.js Express 子系统）部署与调参手册

> 群友纸上交易所：多因子行情引擎 + 订单簿撮合 + 积分绑定。与主站（Python app.py）**完全分离**，
> 独立端口独立启停；主站只放一个跳转按钮，挂了不影响主站。

## 一、目录结构

```
stockserver/
  config.js            ← 全部可调参数（唯一调节入口）
  server.js            ← Express 入口：路由/SSE/行情定时器/日切接线
  engine/market.js     ← 行情引擎：多因子模型（牛熊/板块/均值回归/事件/涨跌停/日线聚合/历史预生成）
  engine/matching.js   ← 撮合引擎：做市商五档 + 玩家价格-时间优先 + 大单冲击 + 集合竞价
  services/accounts.js ← 账户：T+1/冻结/交割单/盈亏统计/持久化（含 SQLite 改造方案注释）
  services/wallet.js   ← 积分绑定：grant/deposit/withdraw → 主站 /api/stock2/wallet
  public/stock.html    ← 前端单页（Tailwind + Chart.js，全部本地 vendor）
  public/vendor/       ← chart.umd.js / tailwind.js（离线可用，无 CDN 依赖）
```

## 二、部署启动命令（服务器）

```bash
# 1. 更新代码
cd /opt/group_quiz && git pull

# 2. 首次：安装依赖（仅 express 一个依赖）
cd /opt/group_quiz/stockserver && npm install --no-audit --no-fund

# 3. 配置环境变量（与主站一致的内部密钥）
export STOCK2_KEY="换成长随机串"          # 主站与子系统必须一致（app.py 读同一环境变量）
export STOCK2_MAIN_BASE="http://127.0.0.1:8787"   # 主站地址（测试服填 8788）
export STOCK2_PORT=8790                   # 子系统端口
export STOCK2_PERSIST=1                   # 可选：账户数据落盘 JSON，重启保留

# 4. 启动（前台试跑）
node server.js
#    生产：systemd / pm2 / nohup 皆可，例：
#    nohup node server.js >> /opt/group_quiz/stock2.log 2>&1 &

# 5. 主站重启（放行 wallet 接口需要新代码）
systemctl restart group-quiz
```

验证：浏览器打开 `http://<host>:8790/stock?pass=<通行证>&sig=<签名>`，或从主站首页点
【18 / STOCK2 模拟炒股2】按钮（自动带票跳转）。

## 三、主站嵌入（已完成的部分）

1. **按钮**：`index.html` 模块网格新增 `<button class="module" data-stock2>…模拟炒股2…</button>`；
2. **跳转**：`js/boot.js` 全局点击委托增加 `data-stock2` 分支 → `openStock2()`：
   `location.href = 协议//主机:8790/stock?pass=…&sig=…&name=…`；
3. **积分绑定接口**：`app.py` 新增 `_stock2_api()`（`/api/stock2/wallet`，在进站口令**之前**拦截，
   `X-Stock2-Key` 密钥 + `pass/sig` 验签双重保护）：
   - `action=query`  查站内积分
   - `action=grant`  **一次性赠送 10 万积分**（幂等：`data["stock2"]["granted"]` 按通行证记账）
   - `action=deposit/withdraw`  站内积分 ↔ 炒股现金（银证转账）
   全部持主站 LOCK 写 state.json（单写者锁原则不破，Node 不直接碰 state.json）。
4. **跨页面传 userId 的方案**：主站通行证 `pass+sig` 作为 URL 票据跳转子系统，子系统用同一
   `SECRET`（HMAC-SHA256 前 32 位）验签后签发子站 cookie（`stock2_uid=uid.hmac`，7 天）。
   sig 是身份本体：同机部署直接传参可用；跨域部署请改走反向代理同域挂载（nginx 尚未引入时，
   可用 Node 侧 http-proxy），或升级为主站签发短期一次性 ticket。

## 四、参数调节速查（全部在 `stockserver/config.js`）

| 想改什么 | 参数 | 默认 | 说明 |
|---|---|---|---|
| 行情刷新频率 | `TICK_MS` | 300 | 引擎步进间隔（ms）；SSE 逐 tick 推送 |
| 一个交易日多长 | `TICKS_PER_DAY` | 240 | 240×300ms = 72 秒一天 |
| 集合竞价窗口 | `OPEN_CALL_MS` | 5000 | 每日开盘前收集委托时长（ms） |
| 日线根数 | `HISTORY_DAYS` | 130 | 预生成历史（≥120 根 K 线） |
| 波动率基准 | `VOL_BASE` | 0.0022 | 单 tick 特质波动（蓝筹档）；×个股 vol 倍率 |
| 妖股疯狂度 | `VOL_HIGH_MULT` / `VOL_BUBBLE` | 2.2 / 1.5 | 题材股倍率 / 高位波动放大 |
| 大盘牛熊 | `REGIME_SPEED` / `REGIME_VOL` | 0.0025 / 0.018 | 越小牛熊周期越长 |
| 板块联动 | `SECTOR_BETA_M` / `SECTOR_AR` | 0.55 / 0.985 | 跟随大盘 / 板块惯性 |
| 价值回归 | `MEAN_REVERT` | 0.004 | 价格围绕中枢回归强度（防无限漂移） |
| 事件概率 | `EVENT_PER_TICK` / `EVENT_SECTOR_P` | 0.004 / 0.02 | 个股公告 / 每日板块政策 |
| 事件强度 | `EVENT_GAP_MAX` | 0.06 | 跳空上限 ±6% |
| 停牌概率/天数 | `HALT_P` / `HALT_DAYS_*` | 0.12 / 1~3 | 事件中重大事项停牌 |
| **初始资金** | `START_CASH` | 100000 | 与主站赠送积分一致 |
| **佣金** | `COMMISSION_RATE` / `COMMISSION_MIN` | 0.00025 / 5 | 万 2.5、最低 5 点（双边） |
| **印花税** | `STAMP_TAX` | 0.0005 | 卖出单边 0.05% |
| 涨跌停 | `PRICE_LIMIT` | 0.10 | ±10%，硬约束（委托越界=废单） |
| 大单冲击 | `IMPACT_K` / `INVENTORY_*` | 0.55 / 0.97 / 0.05 | 冲击系数/衰减/上限 |
| 盘口深度 | `SPREAD` / `DEPTH_BASE` | 0.002 / 800 | 价差 / 每档基准深度 |
| 赠送积分 | `GRANT_AMOUNT`（主站 `app.py STOCK2_GRANT`） | 100000 | 每人一次性 |
| 绑定开关 | `STOCK2_MAIN_ENABLED` | 1 | 置 0 = 纯单机模拟盘 |
| 持久化开关 | `STOCK2_PERSIST` | 0 | 置 1 = 账户 JSON 落盘重启保留 |

新增股票/改板块：`engine/market.js` 顶部 `STOCK_DEFS` / `SECTORS`（vol = 波动倍率，
blue = 蓝筹低波动，floatCap = 流通盘百万股——影响盘口深度、换手率、冲击吞吐）。

## 五、经济学设计对照（为什么它像真股市）

| 现实规律 | 引擎实现 |
|---|---|
| 牛熊周期 | 大盘 regime AR(1) 慢变量调制漂移（牛市漂移放大） |
| 板块轮动/同板块相关性 | 板块 AR(1) 因子 + 个股板块 β；板块政策事件整体跳变 |
| 价格围绕价值 | 内在价值中枢（慢游走）+ κ·log(中枢/价格) 均值回归 |
| 妖股高位剧烈波动 | 泡沫度（偏离中枢）放大波动率，回归力不变 → 见顶回落涌现 |
| 大单推动价格 | 做市商库存偏移 = 冲击函数 ln(1+量/吞吐)，随时间衰减回归 |
| 小单摩擦 | 五档价差 + 佣金最低 5 点 + 整手限制 |
| 涨跌停连板/封单 | 日内价格硬钳制 ±10%；涨停无卖档、买单排队（封单量展示） |
| 跳空缺口 | 事件跳变公允价、停牌复牌补漂移、集合竞价定价 |
| 量比/换手率 | 逐 tick 成交量模型（流通盘×目标换手×噪声）+ 玩家真实成交回填 |
| T+1 / 印花税 | 日切解冻（持仓 avail、卖出资金）；卖出单边印花税 |

## 六、测试

```bash
node server.js            # 前台起服
curl http://127.0.0.1:8790/api/state   # 行情快照（16 只股票、131 根日线）
```
浏览器：`http://127.0.0.1:8790/stock`（游客看盘）；从主站点按钮进入 = 登录态。
多轮测试项：限价委托/撤单、部分成交、T+1 不可卖、涨跌停废单/封单、停牌停摆、
公告跳空、K 线 130 根、分时均价、五档排队、龙虎榜日切、银证转账。
