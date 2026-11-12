'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');
const os = require('node:os');
process.env.STOCK2_PERSIST = '0';
const { Accounts } = require('./services/accounts');
const { Wallet } = require('./services/wallet');
const { Matching } = require('./engine/matching');

function setup(cash = 100000) {
  const accounts = new Accounts();
  const user = accounts.ensure('test-user', 'Test');
  user.cash = cash;
  user.linked = true;
  user.granted = true;
  const stock = { sid: 'TEST', name: 'Test', last: 10, logPrevClose: Math.log(10), floatCap: 3, halted: false, day: {} };
  const market = { stocks: new Map([[stock.sid, stock]]), day: 1, tickInDay: 1, phase: 'open' };
  return { accounts, user, stock, market, matching: new Matching(market, accounts) };
}

function order(user, side, qty, price = 10) {
  return { uid: user.uid, oid: 'O1', sid: 'TEST', name: 'Test', side, price, qty, filled: 0,
    day: 1, status: '已报', amount: 0, commission: 0,
    frozen: side === 'buy' ? price * qty + Math.max(5, price * qty * 0.00025) : 0 };
}

test('转出先占用余额，并发转出和下单不能重复花费', async () => {
  const { accounts, user, matching } = setup(1005);
  const wallet = new Wallet();
  let finish;
  let calls = 0;
  wallet._callMain = () => { calls++; return new Promise(resolve => { finish = resolve; }); };
  const first = wallet.withdraw(user.uid, user.uid, 'sig', 1005, accounts);
  assert.equal(user.cash, 0);
  await assert.rejects(wallet.withdraw(user.uid, user.uid, 'sig', 1005, accounts), /现金不足/);
  assert.equal(matching.placeOrder({ uid: user.uid, sid: 'TEST', side: 'buy', price: 10, qty: 100 }).ok, false);
  assert.equal(calls, 1);
  finish({ pts: 1005 });
  assert.deepEqual(await first, { pts: 1005, cash: 0 });
});

test('跨日解冻扣除在途卖单，持仓 1000 股不能卖出 1100 股', () => {
  const { accounts, user, stock, market, matching } = setup(0);
  user.positions.set('TEST', { qty: 1000, avail: 1000, cost: 10 });
  assert.equal(matching.placeOrder({ uid: user.uid, sid: 'TEST', side: 'sell', price: 10.5, qty: 100 }).ok, true);
  accounts.onDayClose(1, () => 10);
  market.day = 2;
  assert.equal(user.positions.get('TEST').avail, 900);
  assert.equal(matching.placeOrder({ uid: user.uid, sid: 'TEST', side: 'sell', price: 10.5, qty: 1000 }).ok, false);
  assert.equal(matching.placeOrder({ uid: user.uid, sid: 'TEST', side: 'sell', price: 10.5, qty: 900 }).ok, true);
  accounts.onDayClose(2, () => 10);
  assert.equal(user.positions.get('TEST').avail, 0);
  stock.last = 10.6;
  matching.onTick();
  assert.equal(user.trades.reduce((sum, t) => sum + t.qty, 0), 1000);
  assert.equal(user.positions.size, 0);
});

test('部分成交撤单只退剩余冻结额，最低佣金不重复退回', () => {
  const { accounts, user } = setup(10000);
  const o = order(user, 'buy', 200);
  accounts.freezeOrder(o);
  accounts.execFill(o, 10, 100);
  o.filled = 100;
  accounts.unfreezeOrder(o, 100);
  assert.equal(user.cash, 8995);
  assert.equal(user._frozenBuy, 0);
  assert.equal(o.frozen, 0);
  assert.equal(user.stats.fees, 5);
  assert.equal(user.positions.get('TEST').cost, 10.05);
});

test('多次部分成交按整单累计佣金，成交让价正确退回', () => {
  for (const qty of [200, 10000]) {
    const { accounts, user } = setup(100005);
    const o = order(user, 'buy', qty);
    accounts.freezeOrder(o);
    accounts.execFill(o, 9.8, 100);
    o.filled = 100;
    accounts.execFill(o, 9.9, qty - 100);
    o.filled = qty;
    const amount = 9.8 * 100 + 9.9 * (qty - 100);
    const fee = Math.max(5, amount * 0.00025);
    assert.ok(Math.abs(user.cash - (100005 - amount - fee)) < 0.000001);
    assert.ok(Math.abs(user.stats.fees - fee) < 0.000001);
    assert.equal(user._frozenBuy, 0);
    assert.equal(o.frozen, 0);
  }
});

test('切换账号时新票据优先于旧令牌，转入两端属于同一账号', async () => {
  const { accounts, user } = setup(0);
  const other = accounts.ensure('other-user', 'Other');
  other.linked = true;
  const source = fs.readFileSync(path.join(__dirname, 'server.js'), 'utf8');
  let middleware;
  const cfg = require('./config');
  const context = { crypto, cfg, accounts, Buffer, app: { use(fn) { middleware = fn; } } };
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function verifySig('), source.indexOf('const app =')), context);
  vm.runInContext(source.match(/app\.use\(\(req, res, next\) => \{[\s\S]*?\n\}\);/)[0], context);
  const sig = crypto.createHmac('sha256', cfg.SECRET).update(other.uid).digest('hex').slice(0, 32);
  const oldToken = crypto.createHmac('sha256', cfg.SECRET + ':stock2').update(user.uid).digest('hex').slice(0, 32);
  const req = { query: { pass: other.uid, sig }, headers: { 'x-s2-uid': user.uid, 'x-s2-tok': oldToken } };
  let next = 0;
  middleware(req, { setHeader() {} }, () => { next++; });
  assert.equal(next, 1);
  assert.equal(req.uid, other.uid);
  const wallet = new Wallet();
  wallet._callMain = async (_, args) => { assert.equal(args.pass, other.uid); return { pts: 0 }; };
  await wallet.deposit(req.uid, req.query.pass, req.query.sig, 100, accounts);
  assert.equal(user.cash, 0);
  assert.equal(other.cash, 100);
});

test('切换账号时前端刷新本地令牌', async () => {
  const html = fs.readFileSync(path.join(__dirname, 'public', 'stock.html'), 'utf8');
  const local = new Map([['stock2-token', JSON.stringify({ uid: 'old-user', tok: 'old-token' })]]);
  const session = new Map();
  const storage = map => ({ getItem: key => map.get(key) || null, setItem: (key, value) => map.set(key, value) });
  let calls = 0;
  const context = { URLSearchParams, location: { search: '?pass=new-user&sig=new-sig' },
    localStorage: storage(local), sessionStorage: storage(session),
    fetch: async url => {
      calls++;
      assert.equal(new URL(url, 'http://test').searchParams.get('pass'), 'new-user');
      return { json: async () => ({ ok: true, uid: 'new-user', tok: 'new-token' }) };
    } };
  vm.createContext(context);
  vm.runInContext(html.slice(html.indexOf('const qs ='), html.indexOf('const $ =')), context);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls, 1);
  assert.deepEqual(JSON.parse(local.get('stock2-token')), { uid: 'new-user', tok: 'new-token' });
});

test('持久化重启撤销未完成委托，买入资金和可卖股数只解冻一次', () => {
  const { accounts, user, stock, matching } = setup();
  user.positions.set('TEST', { qty: 1000, avail: 1000, cost: 10 });
  const buy = matching.placeOrder({ uid: user.uid, sid: 'TEST', side: 'buy', price: 9.5, qty: 200 });
  assert.equal(buy.ok, true);
  matching._exec(matching.orders.get(buy.oid), 9.5, 100, matching.quoteOf(stock, 10));
  assert.equal(matching.placeOrder({ uid: user.uid, sid: 'TEST', side: 'sell', price: 10.5, qty: 100 }).ok, true);
  assert.equal(user.positions.get('TEST').avail, 900);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stock2-regression-'));
  const cfg = require('./config');
  const previous = { persist: cfg.PERSIST, file: cfg.PERSIST_FILE };
  let restored;
  try {
    cfg.PERSIST_FILE = path.join(dir, 'accounts.json');
    fs.writeFileSync(cfg.PERSIST_FILE, JSON.stringify(accounts._serialize()));
    cfg.PERSIST = true;
    restored = new Accounts();
    const loaded = restored.getUser(user.uid);
    assert.equal(loaded.cash, 99045);
    assert.equal(loaded._frozenBuy, 0);
    assert.equal(loaded.positions.get('TEST').qty, 1100);
    assert.equal(loaded.positions.get('TEST').avail, 1000);
    assert.equal(loaded.orders.length, 0);
    assert.equal(loaded.trades.length, 1);
    assert.equal(loaded.stats.fees, 5);
    fs.writeFileSync(cfg.PERSIST_FILE, JSON.stringify(restored._serialize()));
    const again = new Accounts().getUser(user.uid);
    assert.equal(again.cash, loaded.cash);
    assert.equal(again.positions.get('TEST').avail, 1000);
  } finally {
    if (restored) clearTimeout(restored._saveTimer);
    cfg.PERSIST = previous.persist;
    cfg.PERSIST_FILE = previous.file;
    fs.rmSync(dir, { recursive: true });
  }
});

test('停牌期间买卖旧单均不成交，复牌后恢复撮合', () => {
  for (const side of ['buy', 'sell']) {
    const { user, stock, matching } = setup();
    user.positions.set('TEST', { qty: 100, avail: 100, cost: 10 });
    const price = side === 'buy' ? 9.9 : 10.1;
    const placed = matching.placeOrder({ uid: user.uid, sid: 'TEST', side, price, qty: 100 });
    assert.equal(placed.ok, true);
    assert.equal(user.trades.length, 0);
    stock.halted = true;
    stock.last = side === 'buy' ? 9.8 : 10.2;
    matching.onTick();
    matching.runOpenCallAuction();
    assert.equal(user.trades.length, 0);
    assert.equal(matching.orders.get(placed.oid).filled, 0);
    assert.equal(matching.placeOrder({ uid: user.uid, sid: 'TEST', side, price, qty: 100 }).ok, false);
    stock.halted = false;
    matching.onTick();
    assert.equal(user.trades.reduce((sum, t) => sum + t.qty, 0), 100);
  }
});

test('挂单总资产包含买入冻结额，部分成交和撤单只减少实际费用', () => {
  const { accounts, user, stock, matching } = setup();
  const placed = matching.placeOrder({ uid: user.uid, sid: 'TEST', side: 'buy', price: 9.5, qty: 200 });
  assert.equal(placed.ok, true);
  assert.equal(accounts.totalOf(user, () => 9.5), 100000);
  assert.equal(accounts.view(user, () => 9.5).Total, 100000);
  matching._exec(matching.orders.get(placed.oid), 9.5, 100, matching.quoteOf(stock, 10));
  assert.equal(accounts.view(user, () => 9.5).Total, 99995);
  assert.equal(matching.cancelOrder(user.uid, placed.oid).ok, true);
  assert.equal(accounts.view(user, () => 9.5).Total, 99995);
  const html = fs.readFileSync(path.join(__dirname, 'public', 'stock.html'), 'utf8');
  const context = { ME: accounts.view(user, () => 9.5) };
  vm.createContext(context);
  vm.runInContext(html.match(/function meTotal\(\) \{[^\n]*\}/)[0], context);
  assert.equal(context.meTotal(), 99995);
  context.ME = null;
  assert.equal(context.meTotal(), 0);
});

test('一次清仓和分批清仓的已实现盈亏等于现金净变化', () => {
  for (const qty of [100, 200]) {
    const { accounts, user } = setup(10000);
    const buy = order(user, 'buy', qty);
    accounts.freezeOrder(buy);
    accounts.execFill(buy, 10, qty);
    buy.filled = qty;
    accounts.onDayClose(1, () => 10);
    const sell = order(user, 'sell', qty, 12);
    accounts.freezeOrder(sell);
    for (let filled = 0; filled < qty; filled += 100) {
      accounts.execFill(sell, 12, 100);
      sell.filled += 100;
    }
    assert.equal(user.positions.size, 0);
    const proceeds = 12 * qty - 5 - 12 * qty * 0.0005;
    const expected = proceeds - (10 * qty + 5);
    assert.ok(Math.abs(user.stats.realized - expected) < 0.000001);
    accounts.onDayClose(2, () => 12);
    assert.ok(Math.abs(user.cash - 10000 - user.stats.realized) < 0.000001);
    assert.ok(Math.abs(accounts.view(user, () => 12).realized - Math.round(expected * 100) / 100) < 0.000001);
  }
});

test('分时切日 K 清除纵轴限制，旧分时响应不能覆盖日 K', async () => {
  const html = fs.readFileSync(path.join(__dirname, 'public', 'stock.html'), 'utf8');
  const chart = { data: {}, options: { scales: { y: {} } }, update() {} };
  const ticks = { ok: true, prevClose: 10, open: 10, ticks: [{ t: 1, p: 10, v: 100 }, { t: 2, p: 10.1, v: 100 }] };
  const daily = { ok: true, bars: [{ d: 1, o: 20, h: 22, l: 18, c: 21 }, { d: 2, o: 21, h: 24, l: 20, c: 23 }], ma5: [null, null], ma20: [null, null] };
  const context = { sel: 'TEST', chartMode: 'minute', authHeaders: () => ({}), chartOf: () => chart,
    fetch: async url => ({ json: async () => url.includes('/ticks/') ? ticks : daily }) };
  vm.createContext(context);
  vm.runInContext(html.slice(html.indexOf('async function renderMinute()'), html.indexOf('function renderPnl()')), context);
  await context.renderMinute();
  assert.ok(chart.options.scales.y.max < 18);
  context.chartMode = 'daily';
  await context.renderDaily();
  assert.equal(Object.hasOwn(chart.options.scales.y, 'min'), false);
  assert.equal(Object.hasOwn(chart.options.scales.y, 'max'), false);
  assert.equal(chart.data.datasets[0].type, 'bar');
  context.chartMode = 'minute';
  let finish;
  context.fetch = () => new Promise(resolve => { finish = resolve; });
  const previous = context.renderMinute();
  context.chartMode = 'daily';
  finish({ json: async () => ticks });
  await previous;
  assert.equal(chart.data.datasets[0].type, 'bar');
  assert.equal(Object.hasOwn(chart.options.scales.y, 'min'), false);
  context.fetch = async () => ({ json: async () => ticks });
  context.chartMode = 'minute';
  await context.renderMinute();
  assert.ok(chart.options.scales.y.max < 18);
});

test('转出失败退回占用余额', async () => {
  const { accounts, user } = setup(100);
  const wallet = new Wallet();
  wallet._callMain = async () => { throw new Error('主站拒绝'); };
  await assert.rejects(wallet.withdraw(user.uid, user.uid, 'sig', 100, accounts), /主站拒绝/);
  assert.equal(user.cash, 100);
});
