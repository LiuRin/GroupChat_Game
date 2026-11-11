'use strict';
/* config.js — 模拟炒股2 全部可调参数（唯一调节入口，改这里即可，无需动引擎代码）
 *
 * 调参速查（详见 README-stock2.md「参数调节」）：
 *   刷新/节奏   TICK_MS / TICKS_PER_DAY / OPEN_CALL_MS
 *   波动率      VOL_BASE / VOL_HIGH_MULT / 高位波动放大 VOL_BUBBLE
 *   事件概率    EVENT_PER_TICK / EVENT_SECTOR_P / GAP 强度表
 *   初始资金    START_CASH（默认 100000，与主站「十万积分」绑定）
 *   手续费      COMMISSION_RATE / COMMISSION_MIN / STAMP_TAX（卖出印花税）
 *   涨跌停      PRICE_LIMIT（0.10 = ±10%）
 *   绑定主站    MAIN_BASE / STOCK2_KEY / GRANT_AMOUNT
 */

module.exports = {
  // ── 服务 ──────────────────────────────────────────────────────────
  PORT: parseInt(process.env.STOCK2_PORT || '8790', 10),   // 子系统端口（与主站 8787/8788 分离）
  MAIN_BASE: process.env.STOCK2_MAIN_BASE || 'http://127.0.0.1:8787', // 主站地址（积分绑定用）
  STOCK2_KEY: process.env.STOCK2_KEY || 'gq-stock2-internal-key',      // 内部密钥，须与主站环境变量一致
  MAIN_ENABLED: process.env.STOCK2_MAIN_ENABLED !== '0',  // 置 0 = 不绑主站积分，纯单机模拟盘
  SECRET: process.env.STOCK2_SECRET || 'gq-30d-20261104', // 与主站 gq/auth.py 的 SECRET 一致，用于验签 pass+sig

  // ── 节奏（模拟速度）──────────────────────────────────────────────
  TICK_MS: 300,             // 引擎步进间隔（ms）。300ms × 240 步 = 一个交易日真实时长 72 秒
  TICKS_PER_DAY: 240,       // 每交易日分时 tick 数（对应 A 股一天 240 分钟，1 tick ≈ 1 分钟行情）
  OPEN_CALL_MS: 5000,       // 每日开盘集合竞价窗口时长（ms），窗口内收集委托、只挂不撮
  HISTORY_DAYS: 130,        // 预生成历史日线条数（≥120 根，满足 K 线需求）
  PERSIST: process.env.STOCK2_PERSIST === '1', // 置 1 = 账户数据落盘 JSON，重启保留（见 accounts.js 的 sqlite 改造方案注释）
  PERSIST_FILE: process.env.STOCK2_PERSIST_FILE || '',

  // ── 波动/漂移（对数收益尺度）──────────────────────────────────────
  VOL_BASE: 0.0022,         // 个股单 tick 特质波动基准（蓝筹档）；日化 ≈ 0.0022*√240 ≈ 3.4%
  VOL_HIGH_MULT: 2.2,       // 题材/妖股波动倍率（高位股更疯狂）
  VOL_BUBBLE: 1.5,          // 价格高于价值中枢时波动放大的最大加成倍率（泡沫越大越颠）
  BUBBLE_REF: 0.35,         // 高出中枢 35% 时波动放大到满倍率
  MARKET_VOL: 0.0009,       // 大盘指数单 tick 噪声（日化 ≈1.4%）
  MARKET_DRIFT: 0.000006,   // 130 交易日 ≈ +20%（贴近宽基长期年化 8-10%）    // 大盘长期年化漂移（每 tick 极小，靠牛熊 regime 起作用）
  REGIME_SPEED: 0.0025,     // 牛熊 regime 的 AR(1) 回归速度（越小 = 牛熊周期越长）
  REGIME_VOL: 0.018,        // regime 慢变量扰动
  SECTOR_VOL: 0.0016,       // 板块指数单 tick 自身波动
  SECTOR_BETA_M: 0.55,      // 板块对大盘的跟随系数（β>0：大盘涨板块普遍红）
  SECTOR_AR: 0.985,         // 板块 AR(1) 惯性（越接近 1 板块趋势越延续）
  STOCK_BETA_S: 1.0,        // 个股对板块的默认跟随系数（个股可覆盖）
  STOCK_BETA_M: 0.35,       // 个股对大盘的残余敏感度
  MEAN_REVERT: 0.004,       // 价值回归强度 κ：log(中枢/现价) 每 tick 拉回比例（防无限漂移的关键）
  VALUE_WALK: 0.0006,       // 内在价值中枢慢速随机游走幅度（基本面缓慢变化）

  // ── 事件系统 ──────────────────────────────────────────────────────
  EVENT_PER_TICK: 0.004,    // 每 tick 任一股票触发个股事件的概率（240 tick/日 → 单股日均 ~1 事件）
  EVENT_SECTOR_P: 0.02,     // 每日开盘触发板块级政策事件的概率（利好/利空整个板块）
  EVENT_GAP_MAX: 0.06,      // 事件跳空强度上限（±6%，业绩预告/政策力度随机）
  HALT_P: 0.12,             // 事件中「重大事项停牌」占比
  HALT_DAYS_MIN: 1,         // 停牌最短交易日数
  HALT_DAYS_MAX: 3,         // 停牌最长沙交易日数
  EVENT_TYPES: [            // 事件池：文案模板 + 方向偏置（bias>0 利好）
    { t: '业绩预告', bias: 1, txt: '发布业绩预增公告，预计净利润同比大幅增长' },
    { t: '业绩预告', bias: -1, txt: '发布业绩预亏公告，净利润同比下滑' },
    { t: '中标', bias: 1, txt: '公告中标重大合同，金额创历史新高' },
    { t: '监管', bias: -1, txt: '收到监管函，涉嫌信息披露违规' },
    { t: '回购', bias: 1, txt: '公告股份回购方案，彰显管理层信心' },
    { t: '减持', bias: -1, txt: '大股东计划减持不超过 2% 股份' },
    { t: '高送转', bias: 1, txt: '披露利润分配预案，拟 10 转 4 派 2' },
    { t: '合作', bias: 1, txt: '与头部大厂签署战略合作框架协议' },
    { t: '诉讼', bias: -1, txt: '涉及重大诉讼，涉案金额占净资产 15%' },
  ],
  SECTOR_EVENTS: [          // 板块级事件（政策）：影响整个板块的公平价中枢
    { t: '政策利好', bias: 1, txt: '行业迎来重磅政策支持，板块景气度上行' },
    { t: '政策利空', bias: -1, txt: '监管新规落地，板块短期承压' },
    { t: '产业规划', bias: 1, txt: '纳入国家级产业规划，长期逻辑强化' },
  ],

  // ── 微结构（盘口/冲击）───────────────────────────────────────────
  SPREAD: 0.002,            // 做市商买卖价差（相对 mid）
  DEPTH_BASE: 800,          // 每档基准深度（股），按流通盘与活跃度缩放
  IMPACT_K: 0.55,           // 大单冲击系数：做市商库存偏移 = ±IMPACT_K × ln(1+成交量/吞吐)
  INVENTORY_PERSIST: 0.97,  // 做市商库存偏移的衰减（越接近 1 冲击越持久）
  INVENTORY_CAP: 0.05,      // 库存偏移上限（对数尺度 ±5%，防单笔巨单掀桌）
  FLOW_NOISE: 0.35,         // 日内成交吞吐的噪声（量比随机性）

  // ── 交易规则（A 股）──────────────────────────────────────────────
  START_CASH: 100000,       // 初始资金（模拟点，与主站绑定发放的十万积分一致）
  COMMISSION_RATE: 0.00025, // 佣金万 2.5（双边）
  COMMISSION_MIN: 5,        // 最低佣金 5 点
  STAMP_TAX: 0.0005,        // 印花税 0.05%（仅卖出收取）
  PRICE_LIMIT: 0.10,        // 涨跌停 ±10%
  T_PLUS_1: true,           // 当日买入次日方可卖出
  SELL_CASH_T1: true,       // 卖出资金 T+1 可用（进 frozenCash，日切解冻）
  UNIT: 100,                // 一手 = 100 股（委托数量须为 100 的整数倍）
  MAX_OPEN_ORDERS: 20,      // 每人未成交委托上限
  FREEZE_RATIO: 0.35,       // 涨停封单强度：买单在涨停价的可成交概率衰减（越高越难买进）
  LOTTERY_TOP: 5,           // 龙虎榜展示人数

  // ── 积分绑定 ──────────────────────────────────────────────────────
  GRANT_AMOUNT: 100000,     // 主站一次性赠送积分（「先给每位玩家增加十万积分」）
};
