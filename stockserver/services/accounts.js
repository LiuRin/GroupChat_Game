'use strict';
/* accounts.js — 用户账户服务：资金/持仓/委托冻结/交割单/盈亏统计/T+1
 *
 * 账户字段（每人互相隔离，userId = 主站通行证 pass id，验签后传入）：
 *   cash        可用资金（卖出资金 T+1 前不入这里，见 frozenCash）
 *   frozenCash  卖出待解冻资金（T+1：日切后并入 cash）
 *   positions   Map sid → { qty 总持仓, avail 可卖（T+1）, cost 摊薄成本 }
 *   orders      委托历史（含状态机：已报/部成/已成/已撤/废单）
 *   trades      交割单（逐笔成交：价/量/金额/佣金/印花税）
 *   favorites   自选股 Set
 *   stats       { realized 累计已实现盈亏, fees 累计费用, dayAssets 每日收盘总资产曲线 }
 *
 * T+1 规则（A 股）：
 *   买入当日：持仓 qty 增加、avail 不变（明日才可卖）→ 日切时 avail 追平 qty
 *   卖出当日：卖出所得进 frozenCash（不可用于新买单）→ 日切时并入 cash
 *
 * 持久化（PERSIST=1 时启用）：
 *   内存为主，每次账户变更后异步写 JSON 快照（stocks-data.json），启动时若存在
 *   则恢复——「重启可选择保留数据」。
 *
 * ── SQLite 持久化改造方案（注释，未启用；需要时按此迁移）────────────────
 *   npm i better-sqlite3
 *   表设计：
 *     users(uid TEXT PK, cash REAL, frozen_cash REAL, realized REAL, fees REAL, created INT)
 *     positions(uid TEXT, sid TEXT, qty INT, avail INT, cost REAL, PRIMARY KEY(uid,sid))
 *     orders(oid TEXT PK, uid TEXT, sid TEXT, side TEXT, price REAL, qty INT,
 *            filled INT, status TEXT, frozen REAL, day INT, ts INT)
 *     trades(no INTEGER PK, oid TEXT, uid TEXT, sid TEXT, side TEXT, price REAL,
 *            qty INT, amount REAL, fee REAL, tax REAL, day INT, ts INT)
 *     day_assets(uid TEXT, day INT, total REAL, PRIMARY KEY(uid,day))
 *   写路径：execFill / freezeOrder / cancelOrder / onDayClose 内同步写库
 *   （better-sqlite3 同步 API，与主流程同一事务边界；每 tick 批量 flush 可选）。
 *   行情引擎不落库（可由确定性因子重放），只落账户与交割——与主站「账户为准」
 *   的原则一致。
 */
const cfg = require('../config');
const fs = require('fs');
const path = require('path');

class Accounts {
  constructor() {
    this.users = new Map();       // uid → user
    this.persistPath = cfg.PERSIST_FILE || path.join(__dirname, '..', 'stocks-data.json');
    if (cfg.PERSIST) this._load();
  }

  /* 用户名解析：优先用主站通行证显示名（进入时传入），兜底 uid 尾 6 位 */
  nameOf(uid) {
    const u = this.users.get(uid);
    return (u && u.name) || ('游客' + uid.slice(-6));
  }

  ensure(uid, name) {
    let u = this.users.get(uid);
    if (!u) {
      u = { uid, name: name || '', cash: 0, frozenCash: 0, _frozenBuy: 0, linked: false, granted: false,
        positions: new Map(), orders: [], trades: [], favorites: new Set(),
        stats: { realized: 0, fees: 0, dayAssets: [] }, created: Date.now() };
      this.users.set(uid, u);
      this._saveSoon();
    }
    if (name && !u.name) { u.name = name; }
    return u;
  }
  getUser(uid) { return this.users.get(uid) || null; }

  /* ── 冻结/解冻（撮合引擎调用）──────────────────────────────────── */
  freezeOrder(order) {
    const u = this.users.get(order.uid);
    if (order.side === 'buy') {
      u.cash -= order.frozen;                       // 可用资金即时扣减（含预估佣金）
      u._frozenBuy += order.frozen;
    } else {
      const pos = u.positions.get(order.sid);
      pos.avail -= (order.qty - order.filled);      // 可卖量冻结
    }
    this._saveSoon();
  }
  unfreezeOrder(order, qty) {
    const u = this.users.get(order.uid);
    if (order.side === 'buy') {
      u.cash += order.frozen;
      u._frozenBuy -= order.frozen;
      order.frozen = 0;
    } else {
      const pos = u.positions.get(order.sid);
      if (pos) pos.avail += qty;
    }
    this._saveSoon();
  }

  /* ── 成交执行（撮合引擎 _exec 调用）：结算冻结 → 持仓/资金 → 交割单 ── */
  execFill(order, price, chunk) {
    const u = this.users.get(order.uid);
    const amount = price * chunk;
    order.amount += amount;
    const totalCommission = Math.max(cfg.COMMISSION_MIN, order.amount * cfg.COMMISSION_RATE);
    const commission = totalCommission - order.commission;
    order.commission = totalCommission;
    let tax = 0;
    if (order.side === 'buy') {
      // 最低佣金按整笔委托累计，剩余冻结额只覆盖未成交数量和待收佣金
      const rem = order.qty - order.filled - chunk;
      const frozen = rem > 0 ? order.price * rem
        + Math.max(0, Math.max(cfg.COMMISSION_MIN, (order.amount + order.price * rem) * cfg.COMMISSION_RATE) - totalCommission) : 0;
      const used = order.frozen - frozen;
      order.frozen = frozen;
      u.cash += used - amount - commission;
      u._frozenBuy -= used;
      // 摊薄成本（含佣金）
      const pos = u.positions.get(order.sid) || { qty: 0, avail: 0, cost: 0 };
      pos.cost = (pos.cost * pos.qty + price * chunk + commission) / (pos.qty + chunk);
      pos.qty += chunk;
      if (!cfg.T_PLUS_1) pos.avail += chunk;         // 非 T+1 模式当天可卖
      u.positions.set(order.sid, pos);
      u.stats.realized -= 0;                          // 已实现盈亏只在卖出侧结算
    } else {
      tax = Math.round(amount * cfg.STAMP_TAX * 100) / 100;   // 印花税仅卖出
      const pos = u.positions.get(order.sid);
      const cost = pos.cost;
      pos.qty -= chunk;                              // avail 已在委托时冻结
      if (pos.qty === 0) u.positions.delete(order.sid);
      // 卖出所得和已实现盈亏均扣除本次佣金、印花税，清仓前保留持仓成本
      const proceeds = amount - commission - tax;
      u.frozenCash += proceeds;
      u.stats.realized += proceeds - cost * chunk;
    }
    u.stats.fees += commission + tax;
    const trade = { no: u.trades.length + 1, ts: Date.now(), day: order.day, oid: order.oid,
      sid: order.sid, name: order.name, side: order.side, price,
      qty: chunk, amount: Math.round(amount * 100) / 100,
      commission: Math.round(commission * 100) / 100, tax: Math.round(tax * 100) / 100 };
    u.trades.push(trade);
    if (u.trades.length > 500) u.trades.shift();      // 交割单上限（防内存膨胀）
    this._saveSoon();
    return commission + tax;
  }

  /* ── 日切（server.js 在行情日切时调用）：T+1 解冻 + 资产曲线快照 ── */
  onDayClose(day, priceOf) {
    for (const u of this.users.values()) {
      u.cash += u.frozenCash;                        // 卖出资金 T+1 解冻
      u.frozenCash = 0;
      for (const [sid, pos] of u.positions) {
        const frozen = u.orders.filter(o => o.sid === sid && o.side === 'sell' && ['已报', '部成'].includes(o.status))
          .reduce((sum, o) => sum + o.qty - o.filled, 0);
        pos.avail = pos.qty - frozen;                // 昨买今可卖，在途卖单继续占用股数
      }
      const total = this.totalOf(u, priceOf);
      u.stats.dayAssets.push({ day, total: Math.round(total * 100) / 100 });
      if (u.stats.dayAssets.length > 200) u.stats.dayAssets.shift();
    }
    this._saveSoon();
  }

  totalOf(u, priceOf) {
    let mv = 0;
    for (const [sid, pos] of u.positions) mv += (priceOf(sid) || 0) * pos.qty;
    return u.cash + u.frozenCash + u._frozenBuy + mv;
  }

  /* ── 视图（GET /api/state 的 me 部分）──────────────────────────── */
  view(u, priceOf) {
    const holdings = [];
    for (const [sid, pos] of u.positions) {
      const px = priceOf(sid) || 0;
      holdings.push({ sid, qty: pos.qty, avail: pos.avail, cost: Math.round(pos.cost * 1000) / 1000,
        price: px, mv: Math.round(px * pos.qty * 100) / 100,
        pl: Math.round((px - pos.cost) * pos.qty * 100) / 100 });
    }
    holdings.sort((a, b) => b.mv - a.mv);
    return {
      cash: Math.round(u.cash * 100) / 100,
      frozenCash: Math.round(u.frozenCash * 100) / 100,
      availCash: Math.round(u.cash * 100) / 100,    // cash 即可用（买入冻结即时扣减）
      Total: Math.round(this.totalOf(u, priceOf) * 100) / 100,
      holdings,
      marketValue: Math.round(holdings.reduce((s, h) => s + h.mv, 0) * 100) / 100,
      realized: Math.round(u.stats.realized * 100) / 100,
      fees: Math.round(u.stats.fees * 100) / 100,
      trades: u.trades.slice(-40).reverse(),        // 最近 40 笔交割
      dayAssets: u.stats.dayAssets.slice(-60),
      favorites: [...u.favorites],
      linked: u.linked, granted: u.granted,
      name: u.name,
    };
  }

  /* ── 持久化（JSON 快照；SQLite 方案见文件头注释）───────────────── */
  _serialize() {
    const out = { users: {} };
    for (const [uid, u] of this.users) {
      out.users[uid] = { name: u.name, cash: u.cash, frozenCash: u.frozenCash, linked: u.linked,
        granted: u.granted, positions: [...u.positions], favorites: [...u.favorites],
        _frozenBuy: u._frozenBuy, orders: u.orders.filter(o => ['已报', '部成'].includes(o.status)),
        stats: u.stats, trades: u.trades, created: u.created };
    }
    return out;
  }
  _load() {
    try {
      if (!fs.existsSync(this.persistPath)) return;
      const raw = JSON.parse(fs.readFileSync(this.persistPath, 'utf8'));
      for (const [uid, r] of Object.entries(raw.users || {})) {
        const u = { uid, name: r.name || '', cash: r.cash || 0, frozenCash: r.frozenCash || 0,
          linked: !!r.linked, granted: !!r.granted, _frozenBuy: r._frozenBuy || 0,
          positions: new Map(r.positions || []), orders: [], trades: r.trades || [],
          favorites: new Set(r.favorites || []), stats: r.stats || { realized: 0, fees: 0, dayAssets: [] },
          created: r.created || Date.now() };
        this.users.set(uid, u);
        // 重启后行情重新生成，未完成委托撤单解冻，不带入新行情
        for (const o of r.orders || []) this.unfreezeOrder(o, o.qty - o.filled);
      }
      console.log('[stock2] 已从', this.persistPath, '恢复', this.users.size, '个账户');
    } catch (e) {
      console.error('[stock2] 恢复持久化数据失败（以全新内存状态启动）:', e.message);
    }
  }
  _saveSoon() {
    if (!cfg.PERSIST) return;
    if (this._saveTimer) return;
    this._saveTimer = setTimeout(() => {
      this._saveTimer = null;
      try { fs.writeFileSync(this.persistPath, JSON.stringify(this._serialize())); }
      catch (e) { console.error('[stock2] 持久化写盘失败:', e.message); }
    }, 800);
  }
}

module.exports = { Accounts };
