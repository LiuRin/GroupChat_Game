'use strict';
/* matching.js — 撮合引擎：做市商五档盘口 + 玩家限价单价格-时间优先撮合
 *
 * 设计（贴近 A 股微结构，不做「纯随机」撮合）：
 *
 *  做市商盘口（流动性来源）
 *    每 tick 以撮合中间价 mid 重挂买卖五档：
 *      ask_i = mid·(1+SPREAD·i·档距系数)，bid_i = mid·(1−SPREAD·i·档距系数)
 *      深度 = DEPTH_BASE·流通盘系数·(0.6~1.4 随机)   ← 盘口厚薄随活跃度变化
 *    做市商是**虚拟对手方**：吸收玩家的成交方向量，其库存偏移 inventory 推动 mid：
 *      inventory ← inventory·INVENTORY_PERSIST ± IMPACT_K·ln(1+成交量/吞吐)
 *      mid = fairPrice·(1+inventory)  且夹在 ±INVENTORY_CAP
 *    → 小单只吃一档（小单摩擦：价差+佣金）；大单吃穿五档并推动 mid（大单冲击，
 *      成交量同步放大）；冲击随时间衰减（库存回归）。
 *
 *  玩家限价单（价格-时间优先，A 股规则）
 *    买入：price ≥ ask 档价 → 与做市商档成交（吃档价），再与簿内玩家卖单成交
 *          （成交价 = 先挂的一方价格，时间优先）；否则挂在簿上等价格过来。
 *    卖出：对称。
 *    部分成交（部成）、撤单（已撤）、废单（价格越界/停牌/数量非整手）全生命周期。
 *
 *  涨跌停（A 股 ±10%）
 *    涨停（last ≥ upLimit）：做市商**不挂卖档**（封死卖盘）→ 买单只排队不成交；
 *      盘口显示「封单」（簿内涨停买单总量 + 系统封单量）；若公允价回落脱离涨停，
 *      卖档恢复（封单打开）。跌停对称：无买档 → 卖单排队难成交。
 *    委托价越出 [dnLimit, upLimit] → 直接废单。
 *
 *  集合竞价（每日开盘前 OPEN_CALL_MS 窗口）
 *    窗口内委托只挂不撮；开盘时按「最大成交量原则」在 ±10% 网格上找均衡价，
 *    一次性撮合交叉委托（开盘价天然包含隔夜事件跳空），未成交部分转入连续竞价。
 */
const cfg = require('../config');

class Matching {
  constructor(market, accounts, hooks) {
    this.market = market;         // 行情引擎引用（mid 锚 = exp(logFair)）
    this.accounts = accounts;     // 账户服务（冻结/成交/交割回调）
    this.hooks = hooks || {};     // { onTrade(trade) }  → 龙虎榜/公告钩子
    this.books = new Map();       // sid → { inventory, asks:[], bids:[] } 做市商档
    this.orders = new Map();      // oid → 玩家限价单（全簿）
    this.oidSeq = 1;
    this.tradeSeq = 1;
    this.todayVol = {};           // 当日玩家成交量（下一 tick 回填行情，量比来源之一）
    this.dayVolumeByUser = {};    // 龙虎榜：uid → 当日成交额
    this._initBooks();
  }

  _initBooks() {
    for (const st of this.market.stocks.values()) {
      this.books.set(st.sid, { inventory: 0, lastMid: st.last });
    }
  }

  /* 中间价 = 公允价 ×(1+库存偏移)：库存偏移即「大单冲击」，逐 tick 衰减回归 */
  midOf(st) {
    const book = this.books.get(st.sid);
    const inv = Math.max(-cfg.INVENTORY_CAP, Math.min(cfg.INVENTORY_CAP, book.inventory));
    return Math.max(0.5, Math.round(st.last * (1 + inv) * 100) / 100);
  }

  /* 生成做市商五档（每 tick 重建；涨跌停时单侧枯竭） */
  quoteOf(st, mid) {
    const prev = Math.round(Math.exp(st.logPrevClose) * 100) / 100;
    const upLimit = Math.round(prev * (1 + cfg.PRICE_LIMIT) * 100) / 100;
    const dnLimit = Math.round(prev * (1 - cfg.PRICE_LIMIT) * 100) / 100;
    const atUp = mid >= upLimit, atDn = mid <= dnLimit;
    const depthScale = st.floatCap * 120;                        // 流通盘越大盘口越厚
    const asks = [], bids = [];
    for (let i = 1; i <= 5; i++) {
      const jitter = 0.6 + 0.8 * Math.abs(keyedNoise(`${st.sid}:${this.market.day}:${this.market.tickInDay}:${i}`));
      const d = Math.max(60, Math.round(cfg.DEPTH_BASE * depthScale / 800 * jitter));
      if (!atUp) asks.push({ price: round2(mid * (1 + cfg.SPREAD * i * 0.6)), qty: d });
      if (!atDn) bids.push({ price: round2(mid * (1 - cfg.SPREAD * i * 0.6)), qty: d });
    }
    // 涨停封单/跌停封单（盘口展示用）：涨停时买一挂巨量买封单、无卖档；跌停相反
    const sealQty = Math.round(depthScale * (3 + 4 * Math.abs(keyedNoise(`seal${st.sid}:${this.market.day}`))));
    return { mid, asks, bids, upLimit, dnLimit, atUp, atDn, sealQty };
  }

  /* ── 委托入口（server.js POST /api/order 调用）────────────────────
   * 校验 → 冻结资金/持仓 → 入簿（集合竞价窗口只挂不撮）。返回 {ok, oid} 或 {ok:false, err} */
  placeOrder({ uid, sid, side, price, qty }) {
    const st = this.market.stocks.get(sid);
    if (!st) return { ok: false, err: '没有这只股票' };
    const q = this.quoteOf(st, this.midOf(st));
    if (st.halted) return { ok: false, err: `${st.name} 停牌中，暂停交易` };
    if (!Number.isInteger(qty) || qty <= 0 || qty % cfg.UNIT !== 0)
      return { ok: false, err: `委托数量须为 ${cfg.UNIT} 股的整数倍` };
    if (qty > cfg.UNIT * 1000) return { ok: false, err: '单笔委托上限 10 万股' };
    if (!(price > 0)) return { ok: false, err: '限价必须大于 0' };
    if (price > q.upLimit || price < q.dnLimit)
      return { ok: false, err: `委托价超出涨跌停区间 [${q.dnLimit.toFixed(2)}, ${q.upLimit.toFixed(2)}]，成为废单` };
    const user = this.accounts.getUser(uid);
    if (!user) return { ok: false, err: '账户不存在' };
    if (user.orders.filter(o => ['已报', '部成'].includes(o.status)).length >= cfg.MAX_OPEN_ORDERS)
      return { ok: false, err: '未成交委托过多，先撤几笔' };
    // T+1 可卖检查
    if (side === 'sell') {
      const pos = user.positions.get(sid);
      const avail = pos ? pos.avail : 0;
      if (avail < qty) return { ok: false, err: `可卖数量不足（T+1：今日买入的明日才能卖，可卖 ${avail}）` };
    }
    // 冻结：买=资金（委托价口径），卖=持仓可卖量
    const estFee = Math.max(cfg.COMMISSION_MIN, price * qty * cfg.COMMISSION_RATE);
    const frozen = side === 'buy' ? price * qty + estFee : 0;
    if (side === 'buy' && user.cash < frozen)
      return { ok: false, err: `可用资金不足：需 ${(frozen).toFixed(2)}（含佣金），可用 ${user.cash.toFixed(2)}` };
    const oid = 'O' + (this.oidSeq++);
    const order = { oid, uid, sid, name: st.name, side, price: round2(price), qty, filled: 0,
      status: '已报', ts: Date.now(), day: this.market.day, frozen, amount: 0, commission: 0 };
    this.accounts.freezeOrder(order);            // 买：扣可用资金；卖：扣 avail
    this.orders.set(oid, order);
    user.orders.push(order);
    // 集合竞价窗口：只挂不撮（开盘时统一撮合）
    if (this.market.phase === 'opencall') return { ok: true, oid, queued: 'opencall' };
    // 连续竞价：立即与做市商档位撮合一次（簿内玩家对手单由下一 tick 的 onTick
    // 价格-时间优先统一撮合——订单簿的权威生命周期只在 onTick，避免双入口竞态）
    const stNow = this.market.stocks.get(sid);
    const quoteNow = this.quoteOf(stNow, this.midOf(stNow));
    this._fillAgainstMaker(order, quoteNow, order.side === 'buy' ? 'asks' : 'bids');
    return { ok: true, oid, status: order.status };
  }

  cancelOrder(uid, oid) {
    const order = this.orders.get(oid);
    if (!order || order.uid !== uid) return { ok: false, err: '委托不存在' };
    if (!['已报', '部成'].includes(order.status)) return { ok: false, err: `委托状态「${order.status}」不可撤` };
    const rem = order.qty - order.filled;
    this.accounts.unfreezeOrder(order, rem);
    order.status = '已撤';
    return { ok: true };
  }

  /* ── 每 tick 撮合主循环（server.js 行情步进后调用）──────────────── */
  onTick(playerVolumes) {
    this.todayVol = {};
    for (const st of this.market.stocks.values()) {
      if (st.halted) continue;
      const book = this.books.get(st.sid);
      // 库存衰减（大单冲击随时间回归）
      book.inventory *= cfg.INVENTORY_PERSIST;
      let mid = this.midOf(st);
      let quote = this.quoteOf(st, mid);
      // 集合竞价定价窗口（前一 tick 收集的开盘委托已由 auction() 处理）
      // 连续竞价撮合：先做市商档，再玩家对玩家
      const buys = [], sells = [];
      for (const o of this.orders.values()) {
        if (o.sid !== st.sid || !['已报', '部成'].includes(o.status)) continue;
        (o.side === 'buy' ? buys : sells).push(o);
      }
      buys.sort((a, b) => b.price - a.price || a.ts - b.ts);
      sells.sort((a, b) => a.price - b.price || a.ts - b.ts);
      for (const o of buys) this._fillAgainstMaker(o, quote, 'asks');
      for (const o of sells) this._fillAgainstMaker(o, quote, 'bids');
      // 玩家对玩家（价格交叉即成交，成交价 = 先挂方价格；时间优先由排序保证）
      this._fillP2P(st, buys, sells, quote);
      // 库存冲击后重算 mid（下一 tick 生效）
      this.books.get(st.sid).lastMid = this.midOf(st);
    }
    // 当日成交量回填行情（量比/换手率的数据源之一）
    return this.todayVol;
  }

  /* 与做市商档位成交：买单 price ≥ ask 档价（从低档往高档吃）；卖单对称 */
  _fillAgainstMaker(o, quote, sideKey) {
    let rem = o.qty - o.filled;
    if (rem <= 0) return;
    const levels = quote[sideKey]; // ask 或 bid 档位数组（已按距 mid 排序）
    for (const lv of levels) {
      if (rem <= 0) break;
      if (o.side === 'buy' && o.price < lv.price) break;
      if (o.side === 'sell' && o.price > lv.price) break;
      const chunk = Math.min(rem, lv.qty);
      if (chunk <= 0) continue;
      this._exec(o, lv.price, chunk, quote);
      lv.qty -= chunk;
      rem -= chunk;
    }
  }

  /* 玩家对玩家交叉撮合（做市商档吃完后剩余的激进单寻找簿内对手单）*/
  _fillP2P(st, buys, sells, quote) {
    for (const b of buys) {
      let rem = b.qty - b.filled;
      if (rem <= 0 || b.status === '已撤') continue;
      for (const s of sells) {
        if (rem <= 0) break;
        if (s.qty - s.filled <= 0 || s.uid === b.uid) continue;  // 不自成交
        if (s.price > b.price) break;                            // 卖价高于买价：无交叉（sells 升序）
        const chunk = Math.min(rem, s.qty - s.filled);
        // 成交价 = 先挂一方的委托价（时间优先原则）
        const px = s.ts <= b.ts ? s.price : b.price;
        this._exec(b, px, chunk, quote, s.uid);
        this._exec(s, px, chunk, quote, b.uid, true);            // 对手方同样记账（被动成交）
        rem -= chunk;
      }
    }
  }

  /* 成交执行：记账（账户服务）+ 交割单 + 冲击 + 成交量 + 状态机 */
  _exec(o, price, chunk, quote, counterParty, passive) {
    const user = this.accounts.getUser(o.uid);
    const fee = this.accounts.execFill(o, price, chunk);            // 冻结结算/持仓/交割单，返回本笔费用
    o.filled += chunk;
    o.status = o.filled >= o.qty ? '已成' : '部成';
    // 大单冲击：做市商库存偏移（买压 → 抬价；卖压 → 压价）
    const book = this.books.get(o.sid);
    const th = Math.max(200, quote && quote.asks.length ? cfg.DEPTH_BASE * 3 : cfg.DEPTH_BASE * 3);
    const dir = o.side === 'buy' ? 1 : -1;
    book.inventory += dir * cfg.IMPACT_K * Math.log(1 + chunk / th) * (passive ? -1 : 1);
    book.inventory = Math.max(-cfg.INVENTORY_CAP, Math.min(cfg.INVENTORY_CAP, book.inventory));
    // 成交量回填（下一 tick 行情量比可见）+ 龙虎榜累计
    this.todayVol[o.sid] = (this.todayVol[o.sid] || 0) + chunk;
    this.dayVolumeByUser[o.uid] = (this.dayVolumeByUser[o.uid] || 0) + price * chunk;
    const trade = { no: this.tradeSeq++, ts: Date.now(), day: this.market.day, oid: o.oid,
      uid: o.uid, sid: o.sid, name: o.name, side: o.side, price, qty: chunk,
      amount: Math.round(price * chunk * 100) / 100, fee: Math.round(fee * 100) / 100 };
    this.hooks.onTrade && this.hooks.onTrade(trade);
  }

  /* ── 集合竞价：最大成交量原则定开盘价，一次性撮合交叉委托 ───────── */
  runOpenCallAuction() {
    const collected = [];
    for (const o of this.orders.values()) {
      if (o.day === this.market.day && ['已报', '部成'].includes(o.status)) collected.push(o);
    }
    for (const st of this.market.stocks.values()) {
      if (st.halted) { st.day.open = st.last; st.day.high = st.last; st.day.low = st.last; continue; }
      const orders = collected.filter(o => o.sid === st.sid);
      const prev = Math.round(Math.exp(st.logPrevClose) * 100) / 100;
      const lo = Math.round(prev * (1 - cfg.PRICE_LIMIT) * 100) / 100;
      const hi = Math.round(prev * (1 + cfg.PRICE_LIMIT) * 100) / 100;
      // 网格上找最大成交量价（含玩家单与做市商意愿：公允价作为做市商的隐含报价中枢）
      const mid = this.midOf(st);
      let bestP = Math.max(lo, Math.min(hi, mid)), bestQ = -1;
      for (let p = lo; p <= hi; p = round2(p + 0.01)) {
        const buyQ = orders.filter(o => o.side === 'buy' && o.price >= p).reduce((s, o) => s + o.qty - o.filled, 0);
        const sellQ = orders.filter(o => o.side === 'sell' && o.price <= p).reduce((s, o) => s + o.qty - o.filled, 0);
        const makerSell = p >= mid ? cfg.DEPTH_BASE * st.floatCap * 3 : 0;  // 做市商愿意在 mid 下方接货/上方出货
        const makerBuy = p <= mid ? cfg.DEPTH_BASE * st.floatCap * 3 : 0;
        const q = Math.min(buyQ + makerBuy, sellQ + makerSell);
        if (q > bestQ) { bestQ = q; bestP = p; }
      }
      // 以 bestP 一次性撮合交叉委托（做市商兜底承接差额）
      const open = bestP;
      st.last = open; st.day.open = open; st.day.high = open; st.day.low = open;
      st.logFair = Math.log(open); // 开盘价即新公允锚（跳空已含在竞价结果中）
      const quote = this.quoteOf(st, open);
      for (const o of orders) {
        let rem = o.qty - o.filled;
        if (rem <= 0) continue;
        if (o.side === 'buy' && o.price >= open) {
          const makerDepth = cfg.DEPTH_BASE * st.floatCap * 3;
          const chunk = Math.min(rem, makerDepth);
          if (chunk > 0) { this._exec(o, open, chunk, quote); rem -= chunk; }
        } else if (o.side === 'sell' && o.price <= open) {
          const makerDepth = cfg.DEPTH_BASE * st.floatCap * 3;
          const chunk = Math.min(rem, makerDepth);
          if (chunk > 0) { this._exec(o, open, chunk, quote); rem -= chunk; }
        }
        if (o.filled < o.qty) o.status = '已报'; // 剩余转入连续竞价
      }
    }
  }

  /* 盘口快照（五档 + 封单标记，供前端渲染） */
  quoteSnapshot(sid) {
    const st = this.market.stocks.get(sid);
    if (!st) return null;
    const mid = this.midOf(st);
    const q = this.quoteOf(st, mid);
    // 簿内玩家委托聚合到档位（真实排队感）
    const playerBids = {}, playerAsks = {};
    for (const o of this.orders.values()) {
      if (o.sid !== sid || !['已报', '部成'].includes(o.status)) continue;
      const rem = o.qty - o.filled;
      const t = o.side === 'buy' ? playerBids : playerAsks;
      t[o.price] = (t[o.price] || 0) + rem;
    }
    return { ...q, playerBids, playerAsks, inventory: Math.round(this.books.get(sid).inventory * 10000) / 10000 };
  }

  /* 龙虎榜日切：返回当日成交额 Top 玩家，并重置累计 */
  dragonTiger() {
    const rows = Object.entries(this.dayVolumeByUser)
      .map(([uid, amount]) => ({ uid, name: this.accounts.nameOf(uid), amount: Math.round(amount) }))
      .sort((a, b) => b.amount - a.amount).slice(0, cfg.LOTTERY_TOP);
    this.dayVolumeByUser = {};
    return rows;
  }

  /* 用户委托列表（含历史状态，交割单另在 accounts） */
  ordersOf(uid) {
    return [...this.orders.values()].filter(o => o.uid === uid)
      .sort((a, b) => b.ts - a.ts).slice(0, 100)
      .map(o => ({ oid: o.oid, sid: o.sid, name: o.name, side: o.side, price: o.price,
        qty: o.qty, filled: o.filled, status: o.status, ts: o.ts, day: o.day }));
  }
}

function round2(x) { return Math.round(x * 100) / 100; }
function keyedNoise(key) { // 轻量确定性噪声（复用 market 的实现思路，避免循环依赖）
  let h = 2166136261;
  for (let i = 0; i < key.length; i++) { h ^= key.charCodeAt(i); h = Math.imul(h, 16777619); }
  return ((h >>> 0) % 10000) / 10000;
}

module.exports = { Matching };
