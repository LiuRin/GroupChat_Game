'use strict';
/* market.js — 行情引擎：后端全局统一演算，所有人行情同步（禁止前端随机）
 *
 * 多因子模型（每 tick 顺序作用，全部在对数收益尺度叠加）：
 *
 *   ① 大盘 regime（牛熊慢趋势）
 *      m_regime ← AR(1) 慢变量；regime>0 牛市（漂移放大）、<0 熊市（漂移收窄为负）
 *      market_ret = 漂移(受 regime 调制) + regime·慢趋势注入 + MARKET_VOL·日内噪声
 *
 *   ② 板块因子（同板块相关性的来源）
 *      sector_ret[b] = SECTOR_BETA_M·market_ret + sector_ar1[b]·SECTOR_AR + 板块噪声
 *      AR(1) 惯性让板块有独立趋势（板块轮动的雏形）；板块指数点位随 logSector 演化
 *
 *   ③ 个股公允价（logFair，撮合层的定价锚）
 *      fair_ret = STOCK_BETA_S·sector_ret + STOCK_BETA_M·market_ret
 *               + MEAN_REVERT·(logValue − logFair)     ← 内在价值中枢回归（防无限漂移的关键）
 *               + 特质噪声 · vol_eff                    ← 高位股波动放大（泡沫项）
 *      logValue（内在价值中枢）慢速随机游走，公告事件可跳变（基本面变化）
 *      vol_eff = base_vol · (1 + VOL_BUBBLE·min(1, 泡沫度/BUBBLE_REF))
 *      → 价格越高于中枢波动越剧烈、回归力恒定 → 「妖股见顶回落」自然涌现
 *
 *   ④ 成交价 ≠ 公允价：真实成交发生在撮合层（matching.js）——做市商围绕公允价挂
 *      五档盘口，玩家大单吃穿档位 → 做市商库存偏移 → mid 被推动（大单冲击），
 *      小单只在买卖一档小量成交（小单摩擦）；详见 matching.js。
 *
 * 事件系统（本文件内）：个股公告（业绩/监管/回购…）→ 中枢跳变 + 公允价即时跳空
 *   （K 线缺口）；板块级政策 → 整个板块中枢跳变（相关性）；重大事项 → 停牌 N 日，
 *   复牌时一次性补齐停牌期间的板块漂移（复牌跳空）。
 *
 * 时间体系：TICK_MS 步进一次；TICKS_PER_DAY 个 tick = 一个交易日（≈1 tick=1 分钟行情）；
 *   每日聚合一根日线（OHLCV）；启动时预生成 HISTORY_DAYS 根历史（同一统计过程，
 *   K 线图看起来就是这只股票真的走了几个月）。
 */
const cfg = require('../config');

// ── 伪随机：mulberry32 可重放；keyedGauss(key) 同 key 同值（跨请求一致的噪声）──
function mulberry32(seed) {
  let a = seed >>> 0;
  return function () {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
function gauss(rng) {
  const u1 = Math.max(rng(), 1e-12), u2 = rng();
  return Math.sqrt(-2 * Math.log(u1)) * Math.cos(2 * Math.PI * u2);
}
function keyedGauss(key) {
  let h = 2166136261;
  for (let i = 0; i < key.length; i++) { h ^= key.charCodeAt(i); h = Math.imul(h, 16777619); }
  return gauss(mulberry32(h >>> 0));
}

// ── 股票池：群梗命名 × 6 大板块；vol 是波动倍率（蓝筹 <1，妖股 >2）──────
const SECTORS = {
  heavy:   { name: '重工制造', beta: 1.10 },
  fashion: { name: '服饰潮流', beta: 1.00 },
  consume: { name: '消费餐饮', beta: 0.85 },
  media:   { name: '传媒文娱', beta: 1.05 },
  tech:    { name: '科技游戏', beta: 1.25 },
  finance: { name: '金融能源', beta: 0.70 },
};
const STOCK_DEFS = [
  { sid: 'ALHS', name: '阿璃黑丝',   sector: 'fashion', base: 15.0, vol: 2.0, blue: false, floatCap: 3.0  }, // 服饰潮流·妖股（群梗）
  { sid: 'LLZN', name: '琉璃智造', sector: 'heavy',   base: 42.0, vol: 0.8, blue: true,  floatCap: 12.0 }, // 重工蓝筹龙头
  { sid: 'FYSH', name: '肥鱼海鲜',   sector: 'consume', base: 8.8,  vol: 1.2, blue: false, floatCap: 4.0  },
  { sid: 'HGCM', name: '红果传媒',   sector: 'media',   base: 21.0, vol: 1.3, blue: false, floatCap: 5.0  },
  { sid: 'BDMC', name: '绊倒猫宠物', sector: 'consume', base: 15.2, vol: 1.1, blue: false, floatCap: 3.5  },
  { sid: 'MYKJ', name: '摸鱼科技',   sector: 'tech',    base: 33.3, vol: 1.8, blue: false, floatCap: 6.0  }, // 科技高波动
  { sid: 'OQCK', name: '鸥气抽卡',   sector: 'tech',    base: 6.6,  vol: 2.4, blue: false, floatCap: 2.0  }, // 全场最妖（欧非两重天）
  { sid: 'MJGL', name: '麻将馆连锁', sector: 'media',   base: 25.6, vol: 0.7, blue: true,  floatCap: 8.0  }, // 蓝筹收租股
  { sid: 'ZYSQ', name: '小凛重工',   sector: 'heavy',   base: 19.9, vol: 1.0, blue: false, floatCap: 5.0  },
  { sid: 'YPSX', name: '音符传媒',   sector: 'media',    base: 27.5, vol: 1.2, blue: false, floatCap: 4.5  },
  { sid: 'QYZQ', name: '群友证券',   sector: 'finance', base: 11.1, vol: 1.5, blue: false, floatCap: 9.0  }, // 牛市旗手（大盘β极高）
  { sid: 'MYYH', name: '冒泡银行',   sector: 'finance', base: 9.9,  vol: 0.6, blue: true,  floatCap: 15.0 }, // 金融蓝筹
  { sid: 'LLYH', name: '龙角宇航',   sector: 'heavy',   base: 55.0, vol: 2.1, blue: false, floatCap: 2.5  }, // 航天题材概念
  { sid: 'HSIG', name: '灰调洋装',   sector: 'fashion', base: 7.7,  vol: 1.4, blue: false, floatCap: 3.0  },
  { sid: 'FYHG', name: '下班火锅',   sector: 'consume', base: 13.5, vol: 1.0, blue: false, floatCap: 5.5  },
  { sid: 'NFNY', name: '凪风能源',   sector: 'finance', base: 16.8, vol: 1.1, blue: false, floatCap: 7.0  }, // 周期股
];

class Market {
  constructor() {
    this.day = 0;                // 当前交易日序号（历史预生成后从 HISTORY_DAYS 起算）
    this.tickInDay = 0;          // 日内 tick 指针
    this.phase = 'opencall';     // opencall(集合竞价窗口) | open(连续竞价)
    this.regime = 0;             // 大盘牛熊慢变量
    this.marketLog = 0;          // 大盘对数点位（点位 = 3000·exp）
    this.marketPrevLog = 0;      // 上一交易日收盘对数（指数涨跌基准）
    this.sectorState = {};       // 板块 AR(1)
    this.sectorLog = {};         // 板块对数点位（点位 = 1000·exp）
    this.sectorPrevLog = {};
    this.stocks = new Map();     // sid → 个股状态
    this.announcements = [];     // 公告推送（最新在前）
    this.rng = mulberry32((Date.now() ^ (process.pid << 13)) & 0x7fffffff);
    this.onDayClose = null;      // 日切回调（server.js 接线：T+1 解冻/龙虎榜日切）
    this._initStocks();
    this._pregenHistory(cfg.HISTORY_DAYS);
  }

  _initStocks() {
    for (const d of STOCK_DEFS) {
      this.stocks.set(d.sid, {
        sid: d.sid, name: d.name, sector: d.sector, blue: d.blue, floatCap: d.floatCap,
        vol: d.vol, base: d.base,
        logValue: Math.log(d.base),    // 内在价值中枢
        logFair: Math.log(d.base),     // 公允价
        logPrevClose: Math.log(d.base),// 昨收（涨跌停基准）
        last: d.base,
        halted: false, haltUntilDay: 0, pendingJump: 0,
        day: this._newDay(d.base),     // 当日分时聚合
        ticks: [],                     // 当日分时 [{t,p,v}]
        dayBars: [],                   // 日线 OHLCV（含预生成历史）
      });
    }
    for (const k of Object.keys(SECTORS)) {
      this.sectorState[k] = 0;
      this.sectorLog[k] = 0;
      this.sectorPrevLog[k] = 0;
    }
  }
  _newDay(price) { return { open: price, high: price, low: price, last: price, vol: 0 }; }

  /* 预生成 HISTORY_DAYS 根日线：同一模型离线快跑（逐 tick），历史与未来同一统计过程。 */
  _pregenHistory(days) {
    for (let d = 0; d < days; d++) {
      this.phase = 'open'; // 预生成跳过集合竞价窗口
      for (let t = 0; t < cfg.TICKS_PER_DAY; t++) {
        if (this.stepTick({}) ) break; // 日切后跳出内层
      }
    }
    this.announcements = [];                     // 预生成期间的公告清空（只保留实时公告）
    for (const st of this.stocks.values()) {
      st.ticks = [];
      st.day = this._newDay(st.last);
      st.dayPrev = st.last;
    }
  }

  indexPoint() { return Math.round(3000 * Math.exp(this.marketLog) * 100) / 100; }
  sectorPoint(k) { return Math.round(1000 * Math.exp(this.sectorLog[k]) * 100) / 100; }
  indexChg() {
    const base = Math.exp(this.marketPrevLog);
    return Math.round((Math.exp(this.marketLog) / base - 1) * 10000) / 100;
  }
  sectorChg(k) {
    return Math.round((Math.exp(this.sectorLog[k]) / Math.exp(this.sectorPrevLog[k]) - 1) * 10000) / 100;
  }

  /* ── 单 tick 演化（连续竞价主循环）。返回 true = 发生日切（新交易日开始）── */
  stepTick(tradeVolByStock) {
    // ① 大盘：牛熊 regime AR(1) + 调制漂移 + 日内噪声
    this.regime = this.regime * (1 - cfg.REGIME_SPEED) + cfg.REGIME_VOL * gauss(this.rng);
    const bull = this.regime > 0 ? 1 : -1;
    const marketRet = cfg.MARKET_DRIFT * (1 + bull * 1.5)
      + this.regime * 0.00008
      + cfg.MARKET_VOL * gauss(this.rng);
    this.marketLog += marketRet;

    // ② 板块：跟随大盘 + AR(1) 惯性 + 噪声（_ret 挂载到 SECTORS 供个股引用）
    for (const k of Object.keys(SECTORS)) {
      this.sectorState[k] = this.sectorState[k] * cfg.SECTOR_AR + 0.0002 * gauss(this.rng);
      const ret = cfg.SECTOR_BETA_M * marketRet + this.sectorState[k] + cfg.SECTOR_VOL * gauss(this.rng);
      this.sectorLog[k] += ret;
      SECTORS[k]._ret = ret;
    }

    // ③ 个股公允价
    for (const st of this.stocks.values()) {
      if (st.halted) { st.ticks.push({ t: this.tickInDay, p: st.last, v: 0, halted: true }); continue; }
      const sec = SECTORS[st.sector];
      const bubble = Math.max(0, st.logFair - st.logValue);                    // 泡沫度（高于中枢）
      const volEff = st.vol * cfg.VOL_BASE
        * (1 + cfg.VOL_BUBBLE * Math.min(1, bubble / cfg.BUBBLE_REF))          // 高位波动放大
        * (st.blue ? 0.6 : 1.0);                                               // 蓝筹低波动
      const betaS = st.sid === 'QYZQ' ? cfg.STOCK_BETA_S * 1.8 : cfg.STOCK_BETA_S; // 券商旗手 β 极高
      const fairRet = betaS * sec._ret
        + cfg.STOCK_BETA_M * marketRet
        + cfg.MEAN_REVERT * (st.logValue - st.logFair)                          // 价值回归
        + volEff * gauss(this.rng);
      st.logFair += fairRet;
      st.last = Math.max(0.5, Math.round(Math.exp(st.logFair) * 100) / 100);    // 地板价 0.5
      // 涨跌停硬约束（A 股 ±10%）：日内价格绝不可能越出昨收 ±10% 带。触板时钳制
      // 价格并打标（撮合层据此封单：涨停无卖档、跌停无买档）；超出的涨跌动能被
      // 「吸收」，下一交易日以新昨收重新开带——连板/一字板由此自然涌现。
      const prevC = Math.exp(st.logPrevClose);
      const upL = Math.round(prevC * (1 + cfg.PRICE_LIMIT) * 100) / 100;
      const dnL = Math.round(prevC * (1 - cfg.PRICE_LIMIT) * 100) / 100;
      if (st.last >= upL) { st.last = upL; st.atLimit = 'up'; }
      else if (st.last <= dnL) { st.last = dnL; st.atLimit = 'dn'; }
      else st.atLimit = null;
      st.logFair = Math.log(st.last);                                           // 回写钳制后的对数
    }

    this.tickInDay++;
    // ④ 成交量 + 分时 + 日内高低开（open 由集合竞价或第一笔 tick 决定）
    this._accVolume(tradeVolByStock || {});
    // ⑤ 事件（公告/停牌/板块政策）
    this._maybeEvents();
    // ⑥ 日切
    if (this.tickInDay >= cfg.TICKS_PER_DAY) { this._settleDay(); return true; }
    return false;
  }

  _accVolume(byStock) {
    const first = this.tickInDay === 1; // 新交易日第一个 tick：确定开盘价
    for (const st of this.stocks.values()) {
      if (st.halted) continue;
      if (first && st.day.open === null) {
        st.day.open = st.last; st.day.high = st.last; st.day.low = st.last;
      }
      // 成交量：流通盘 × 目标日换手（妖股换手更高）× 逐 tick 噪声 + 玩家真实成交量
      const key = `${st.sid}:${this.day}:${this.tickInDay}`;
      const floatShares = st.floatCap * 1e6;
      const targetTurnover = 0.010 + 0.012 * st.vol; // 日换手目标 1%~4%（妖股上限更高）
      const perTick = Math.max(30,
        Math.round(floatShares * targetTurnover / cfg.TICKS_PER_DAY
          * (0.55 + 0.9 * Math.abs(keyedGauss(key)))) + (byStock[st.sid] || 0));
      st.day.vol += perTick;
      st.ticks.push({ t: this.tickInDay, p: st.last, v: perTick });
      if (st.day.open !== null) {
        if (st.last > st.day.high) st.day.high = st.last;
        if (st.last < st.day.low) st.day.low = st.last;
      }
      st.day.last = st.last;
    }
  }

  /* ── 事件系统 ──────────────────────────────────────────────────── */
  _maybeEvents() {
    // 板块级政策事件：每日第一个 tick 判定一次（影响整个板块的中枢 → 相关性跳空）
    if (this.tickInDay === 1 && this.rng() < cfg.EVENT_SECTOR_P) {
      const keys = Object.keys(SECTORS);
      const key = keys[Math.floor(this.rng() * keys.length)];
      const tpl = cfg.SECTOR_EVENTS[Math.floor(this.rng() * cfg.SECTOR_EVENTS.length)];
      const strength = (0.35 + 0.65 * this.rng()) * cfg.EVENT_GAP_MAX * tpl.bias;
      for (const st of this.stocks.values()) {
        if (st.sector !== key || st.halted) continue;
        st.logValue += strength * (0.7 + 0.6 * this.rng()); // 板块内成员感受不同（相关性≠齐涨齐跌）
        st.logFair += strength * 0.6;                        // 公允价即时跳空（缺口）
      }
      this._announce({ day: this.day, type: tpl.t, level: 'sector', sector: SECTORS[key].name,
        text: `【${tpl.t}】${SECTORS[key].name}板块：${tpl.txt}（板块${strength > 0 ? '利好' : '承压'} ${Math.abs(strength * 100).toFixed(1)}%）` });
    }
    // 个股公告：每股每 tick 独立判定
    for (const st of this.stocks.values()) {
      if (st.halted || this.rng() >= cfg.EVENT_PER_TICK) continue;
      const tpl = cfg.EVENT_TYPES[Math.floor(this.rng() * cfg.EVENT_TYPES.length)];
      const strength = (0.3 + 0.7 * this.rng()) * cfg.EVENT_GAP_MAX * tpl.bias;
      if (this.rng() < cfg.HALT_P) {
        // 重大事项停牌：跳空推迟至复牌（复牌补涨/补跌 = 停牌期间漂移累积，天然跳空缺口）
        st.halted = true;
        st.haltUntilDay = this.day + cfg.HALT_DAYS_MIN + Math.floor(this.rng() * (cfg.HALT_DAYS_MAX - cfg.HALT_DAYS_MIN + 1));
        st.pendingJump = strength;
        this._announce({ day: this.day, type: '停牌', level: 'stock', sid: st.sid, name: st.name,
          text: `【停牌】${st.name}：${tpl.txt}，股票停牌，复牌时间另行公告` });
        continue;
      }
      st.logValue += strength;        // 中枢跳变（基本面）
      st.logFair += strength * 0.75;  // 公允价即时跳空（缺口）
      this._announce({ day: this.day, type: tpl.t, level: 'stock', sid: st.sid, name: st.name,
        text: `【${tpl.t}】${st.name}：${tpl.txt}` });
    }
  }
  _announce(a) { this.announcements.unshift({ ...a, ts: Date.now() }); if (this.announcements.length > 60) this.announcements.pop(); }

  /* ── 日切：聚合日线、更新基准、处理复牌 ───────────────────────── */
  _settleDay() {
    for (const st of this.stocks.values()) {
      if (st.halted && this.day >= st.haltUntilDay) {
        // 复牌：跳空 = 事件跳空 + 停牌期间板块漂移补偿（复牌缺口）
        st.halted = false;
        const secRet = SECTORS[st.sector]._ret || 0;
        const jump = (st.pendingJump || 0) + secRet * 5;
        st.logValue += st.pendingJump || 0;
        st.logFair += jump;
        st.pendingJump = 0;
        st.last = Math.max(0.5, Math.round(Math.exp(st.logFair) * 100) / 100);
        st.logFair = Math.log(st.last);
        this._announce({ day: this.day, type: '复牌', level: 'stock', sid: st.sid, name: st.name,
          text: `【复牌】${st.name}：重大事项公告完毕，今日复牌交易` });
      }
      const close = st.halted ? st.last : Math.round(Math.exp(st.logFair) * 100) / 100;
      st.dayBars.push({ d: this.day, o: st.day.open ?? close, h: st.day.high, l: st.day.low, c: close, v: st.day.vol });
      if (st.dayBars.length > 500) st.dayBars.shift();
      st.logPrevClose = Math.log(close);
      st.last = close;
      st.prevClose = close;
      st.ticks = [];
      st.day = this._newDay(null); // open=null：由复牌集合竞价/首 tick 决定
    }
    this.marketPrevLog = this.marketLog;
    for (const k of Object.keys(SECTORS)) this.sectorPrevLog[k] = this.sectorLog[k];
    this.day++;
    this.tickInDay = 0;
    this.onDayClose && this.onDayClose(this.day - 1);
  }

  /* 快照（GET /api/state 的行情部分 + 大盘涨跌家数/板块） */
  snapshot() {
    const stocks = [];
    for (const st of this.stocks.values()) {
      const prev = Math.round(Math.exp(st.logPrevClose) * 100) / 100;
      const chg = st.day.open === null ? 0 : Math.round((st.last / prev - 1) * 10000) / 100;
      stocks.push({
        sid: st.sid, name: st.name, sector: SECTORS[st.sector].name,
        price: st.last, prevClose: prev,
        open: st.day.open, high: st.day.high, low: st.day.low,
        vol: st.day.vol,
        // 换手率%：当日成交量 / 流通盘；量比：当日每分钟均量 / 过去5日每分钟均量
        turnover: Math.round(st.day.vol / (st.floatCap * 1e6) * 10000) / 100,
        volRatio: (() => {
          const mins = Math.max(1, this.tickInDay);
          const bars = (st.dayBars || []).slice(-5);
          const base = bars.length ? bars.reduce((a, b) => a + b.v, 0) / bars.length / 240 : 0;
          return base > 0 ? Math.round((st.day.vol / mins) / base * 100) / 100 : 1.0;
        })(),
        chg, halted: st.halted,
        upLimit: Math.round(prev * (1 + cfg.PRICE_LIMIT) * 100) / 100,
        dnLimit: Math.round(prev * (1 - cfg.PRICE_LIMIT) * 100) / 100,
        volMult: st.vol,
      });
    }
    const up = stocks.filter(s => !s.halted && s.chg > 0).length;
    const down = stocks.filter(s => !s.halted && s.chg < 0).length;
    return {
      day: this.day, tickInDay: this.tickInDay, phase: this.phase,
      index: this.indexPoint(), indexChg: this.indexChg(),
      up, down, flat: stocks.length - up - down,
      stocks,
      sectors: Object.keys(SECTORS).map(k => ({ key: k, name: SECTORS[k].name, point: this.sectorPoint(k), chg: this.sectorChg(k) })),
      announcements: this.announcements.slice(0, 12),
    };
  }
}

module.exports = { Market, STOCK_DEFS, SECTORS, keyedGauss, mulberry32, gauss };
