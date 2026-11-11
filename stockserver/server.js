'use strict';
/* server.js — 模拟炒股2 Express 入口
 *
 * 职责（行情/撮合/账户分封装在 engine/ 与 services/，这里只做接线与路由）：
 *   1. 行情定时器：TICK_MS 步进行情引擎 → 撮合引擎 onTick → SSE 推送摘要
 *      （集合竞价窗口：每交易日开头 OPEN_CALL_MS 只挂不撮，随后 runOpenCallAuction）
 *   2. 日切接线：T+1 解冻（accounts.onDayClose）、龙虎榜日切（matching.dragonTiger）
 *   3. 路由：
 *      GET  /stock                       前端单页（stock.html）
 *      GET  /api/state?pass=&sig=        行情快照 + 我的账户（游客无 me）
 *      GET  /api/events                  SSE：1s 推全局摘要（指数/公告/选中股价）
 *      GET  /api/kline/:sid              日线（≥120 根，含 MA5/MA20）
 *      GET  /api/ticks/:sid              当日分时
 *      POST /api/order                   限价委托 {sid, side, price, qty}
 *      POST /api/cancel                  撤单 {oid}
 *      POST /api/wallet/grant            绑定赠送（幂等十万积分）
 *      POST /api/wallet/deposit          站内积分 → 炒股现金
 *      POST /api/wallet/withdraw         炒股现金 → 站内积分
 *      POST /api/wallet/pts              查询主站积分
 *      POST /api/favorite                自选股增删
 *   4. 认证：/stock?pass=<通行证>&sig=<HMAC 签名>（主站按钮带票跳转）→ 验签
 *      （SECRET 与主站 gq/auth.py 共享）→ 签发子站 cookie（stock2_uid + HMAC），
 *      后续请求凭 cookie；无票 = 游客（只读行情，不能交易）。
 *
 * 与主站分离：独立端口（config.PORT，默认 8790），主站只放一个跳转按钮；
 * 关闭本进程主站不受影响（按钮会提示子系统未启动）。
 */
const express = require('express');
const crypto = require('crypto');
const path = require('path');
const cfg = require('./config');
const { Market, SECTORS } = require('./engine/market');
const { Matching } = require('./engine/matching');
const { Accounts } = require('./services/accounts');
const { Wallet } = require('./services/wallet');

// ── 核心对象组装 ────────────────────────────────────────────────────────
const market = new Market();
const accounts = new Accounts();
const wallet = new Wallet();
const dayVolumeByUser = { day: null, rows: [] };  // 龙虎榜（按交易日缓存）
const matching = new Matching(market, accounts, {
  onTrade: (t) => { /* 预留：逐笔成交钩子（如实时弹幕播报） */ },
});

// ── 验签（与主站 gq/auth.py sign() 同算法：HMAC-SHA256(SECRET, pass) 前 32 位 hex）──
function verifySig(pass, sig) {
  if (!pass || !sig) return false;
  const expect = crypto.createHmac('sha256', cfg.SECRET).update(String(pass)).digest('hex').slice(0, 32);
  return crypto.timingSafeEqual(Buffer.from(expect), Buffer.from(String(sig).slice(0, 32)));
}
function signUid(uid) {
  return crypto.createHmac('sha256', cfg.SECRET + ':stock2').update(uid).digest('hex').slice(0, 32);
}

const app = express();
app.use(express.json());
app.use(express.static(path.join(__dirname, 'public')));

/* ── 认证中间件：cookie 优先，其次 URL 票据（首跳）。uid = 主站通行证 pass id ── */
app.use((req, res, next) => {
  // 认证顺序（2026-11-12 再修正）：本地令牌(请求头) > URL 票据 > cookie。
  // 背景：页内登录后 Set-Cookie 在部分浏览器链路（代理/内嵌内核）下不持久，
  // 造成「登录后刷新又变游客」。现在主令牌由 /api/session 签发、前端存
  // localStorage 并随每个请求带 X-S2-UID/X-S2-TOK 头（签名防伪造，不依赖
  // cookie）；URL 票据（主站按钮带 pass+sig）其次；cookie 仅兜底。
  const hUid = req.headers['x-s2-uid'], hTok = req.headers['x-s2-tok'];
  if (hUid && hTok && signUid(String(hUid)) === String(hTok)) {
    req.uid = String(hUid);
    return next();
  }
  const { pass, sig, name } = req.query;
  if (pass && sig && verifySig(pass, sig)) {
    req.uid = String(pass);
    res.setHeader('Set-Cookie', `stock2_uid=${pass}.${signUid(pass)}; Path=/; Max-Age=604800; SameSite=Lax`);
    if (name) accounts.ensure(req.uid, String(name).slice(0, 16));
    return next();
  }
  const m = (req.headers.cookie || '').match(/stock2_uid=([^.]+)\.([a-f0-9]+)/);
  if (m && signUid(m[1]) === m[2]) { req.uid = m[1]; return next(); }
  next(); // 游客
});

/* 会话签发：拿票据（pass+sig）换本地长期令牌 {uid, tok}（tok = HMAC(uid)）。
 * 主站按钮跳转、页内登录成功后都调它；前端存 localStorage 后随请求带认证头。 */
app.get('/api/session', (req, res) => {
  const { pass, sig, name } = req.query;
  if (!pass || !sig || !verifySig(pass, sig))
    return res.status(403).json({ ok: false, error: '票据验签失败' });
  const uid = String(pass);
  accounts.ensure(uid, String(name || '').slice(0, 16));
  res.json({ ok: true, uid, tok: signUid(uid), name: accounts.nameOf(uid) });
});

/* 页内登录/注册代理：游客在 /stock 页面直接输 ID+密码，由本服务持内部密钥
 * 调主站 /api/stock2/wallet 的 auth 动作（app.py 内复用主站注册/登录全套规则：
 * REG_CAP、迎新 IP 限次、密码哈希、登录锁定），成功后签发本站 cookie——
 * 不用跳回主站重新登录。 */
app.post('/api/auth', async (req, res) => {
  try {
    const { mode, id, password, name } = req.body || {};
    const clientIp = (req.headers['x-forwarded-for'] || req.socket.remoteAddress || '').split(',')[0].trim();
    const r = await fetch(cfg.MAIN_BASE + '/api/stock2/wallet', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Stock2-Key': cfg.STOCK2_KEY,
                 'X-Client-IP': clientIp },
      body: JSON.stringify({ action: mode === 'register' ? 'register' : 'login',
                             id: String(id || ''), password: String(password || ''),
                             name: String(name || '') }),
      signal: AbortSignal.timeout(6000),
    });
    const d = await r.json();
    if (!r.ok || !d.pass) return res.status(r.status || 400).json({ ok: false, error: d.error || '登录失败' });
    // 验签兜底（主站返回的 pass+sig 必须能过本地验签才签 cookie）
    if (!verifySig(d.pass, d.sig)) return res.status(502).json({ ok: false, error: '主站签名校验失败' });
    accounts.ensure(d.pass, d.name || d.id);
    res.setHeader('Set-Cookie', `stock2_uid=${d.pass}.${signUid(d.pass)}; Path=/; Max-Age=604800; SameSite=Lax`);
    res.json({ ok: true, uid: d.pass, tok: signUid(d.pass), pass: d.pass, sig: d.sig, name: d.name || d.id });
  } catch (e) {
    res.status(502).json({ ok: false, error: '主站不可达：' + e.message });
  }
});

/* ── 行情定时器 ────────────────────────────────────────────────────────── */
let sseClients = [];
let lastSnapshot = null;

function engineLoop() {
  try {
    // 集合竞价窗口：只挂不撮（phase=opencall，OPEN_CALL_MS 后开盘）
    if (market.phase === 'opencall') {
      market.tickInDay = 0;
      return;
    }
    // 连续竞价步进：行情演化 → 撮合（玩家成交量回填下一拍行情）
    const newDay = market.stepTick(matching.todayVol);
    matching.onTick();
    if (newDay) {
      // 日切：T+1 解冻 + 资产曲线 + 龙虎榜切日
      const priceOf = (sid) => { const st = market.stocks.get(sid); return st ? st.last : 0; };
      accounts.onDayClose(market.day - 1, priceOf);
      const dt = matching.dragonTiger();
      dayVolumeByUser.day = market.day - 1;
      dayVolumeByUser.rows = dt;
      // 新交易日：进入集合竞价窗口
      market.phase = 'opencall';
      setTimeout(() => {
        try {
          market.phase = 'open';
          matching.runOpenCallAuction();
          broadcast({ type: 'opencall', day: market.day });
        } catch (e) { console.error('[stock2] 集合竞价失败:', e); }
      }, cfg.OPEN_CALL_MS);
      broadcast({ type: 'dayclose', day: market.day - 1 });
    }
    lastSnapshot = { ...market.snapshot() };
    // 每个引擎 tick 推送轻量摘要（指数/现价表/公告计数），前端 1s 节流渲染
    broadcast({
      type: 'tick', day: market.day, tickInDay: market.tickInDay,
      index: market.indexPoint(), indexChg: market.indexChg(),
      prices: [...market.stocks.values()].map(s => ({ sid: s.sid, p: s.last, h: s.halted })),
    });
  } catch (e) {
    console.error('[stock2] 引擎异常（已兜底，服务不中断）:', e);
  }
}
setInterval(engineLoop, cfg.TICK_MS);
// 启动时先走一次集合竞价窗口（首个交易日）
market.phase = 'opencall';
setTimeout(() => { market.phase = 'open'; matching.runOpenCallAuction(); }, cfg.OPEN_CALL_MS);

function broadcast(obj) {
  const line = `data: ${JSON.stringify(obj)}\n\n`;
  for (const res of sseClients) { try { res.write(line); } catch (e) { /* 断开由 close 处理 */ } }
}

/* ── SSE：分时/摘要实时推送 ────────────────────────────────────────────── */
app.get('/api/events', (req, res) => {
  res.writeHead(200, {
    'Content-Type': 'text/event-stream',
    'Cache-Control': 'no-cache',
    Connection: 'keep-alive',
  });
  res.write(`data: ${JSON.stringify({ type: 'hello', uid: req.uid || null })}\n\n`);
  sseClients.push(res);
  req.on('close', () => { sseClients = sseClients.filter(x => x !== res); });
});

/* ── 行情 + 账户快照 ───────────────────────────────────────────────────── */
function priceOf(sid) { const st = market.stocks.get(sid); return st ? st.last : 0; }

app.get('/api/state', (req, res) => {
  const snap = { ...market.snapshot() };
  snap.dragon = { day: market.day, rows: dragonLive() };  // 龙虎榜（当日实时成交额 Top）
  snap.startCash = cfg.START_CASH;               // 前端盈亏统计的分母
  snap.feeRate = cfg.COMMISSION_RATE; snap.feeMin = cfg.COMMISSION_MIN; snap.stamp = cfg.STAMP_TAX;
  snap.tPlus1 = cfg.T_PLUS_1;
  snap.volumeByUser = null;
  if (req.uid) {
    const u = accounts.getUser(req.uid);
    snap.me = u ? accounts.view(u, priceOf) : null;
    snap.myOrders = req.uid ? matching.ordersOf(req.uid).filter(o => o.day === market.day && ['已报', '部成'].includes(o.status)) : [];
    snap.myOrdersAll = req.uid ? matching.ordersOf(req.uid) : [];
  }
  // 板块热度：板块内个股平均涨幅
  snap.sectorHeat = snap.sectors.map(s => {
    const list = snap.stocks.filter(x => x.sector === s.name && !x.halted);
    const avg = list.length ? list.reduce((a, b) => a + b.chg, 0) / list.length : 0;
    return { ...s, avg: Math.round(avg * 100) / 100, count: list.length };
  }).sort((a, b) => b.avg - a.avg);
  res.json({ ok: true, uid: req.uid || null, state: snap, now: Date.now() });
});

/* 盘口快照：五档做市商报价 + 玩家挂单排队 + 涨跌停封单标记 */
app.get('/api/book/:sid', (req, res) => {
  const book = matching.quoteSnapshot(req.params.sid);
  if (!book) return res.status(404).json({ ok: false, error: '没有这只股票' });
  res.json({ ok: true, book });
});

app.get('/api/kline/:sid', (req, res) => {
  const st = market.stocks.get(req.params.sid);
  if (!st) return res.status(404).json({ ok: false, error: '没有这只股票' });
  const bars = st.dayBars.slice(-160);
  // MA5/MA20 均线（日收盘价移动平均，与真实软件口径一致）
  const ma = (n) => bars.map((_, i) => {
    if (i < n - 1) return null;
    let s = 0; for (let j = i - n + 1; j <= i; j++) s += bars[j].c;
    return Math.round(s / n * 1000) / 1000;
  });
  res.json({ ok: true, sid: st.sid, name: st.name, bars, ma5: ma(5), ma20: ma(20) });
});

app.get('/api/ticks/:sid', (req, res) => {
  const st = market.stocks.get(req.params.sid);
  if (!st) return res.status(404).json({ ok: false, error: '没有这只股票' });
  res.json({ ok: true, sid: st.sid, name: st.name, ticks: st.ticks, day: market.day, halted: st.halted,
    open: st.day.open, prevClose: Math.round(Math.exp(st.logPrevClose) * 100) / 100 });
});

/* ── 交易与账户 ────────────────────────────────────────────────────────── */
function requireAuth(req, res) {
  if (!req.uid) { res.status(403).json({ ok: false, error: '请从主站带通行证进入（游客只读行情）' }); return false; }
  return true;
}

app.post('/api/order', (req, res) => {
  if (!requireAuth(req, res)) return;
  const { sid, side, price, qty } = req.body || {};
  const r = matching.placeOrder({ uid: req.uid, sid: String(sid || ''), side: String(side || ''),
    price: parseFloat(price), qty: parseInt(qty, 10) });
  res.json({ ok: !!r.ok, ...r });
});

app.post('/api/cancel', (req, res) => {
  if (!requireAuth(req, res)) return;
  res.json(matching.cancelOrder(req.uid, String(req.body?.oid || '')));
});

app.post('/api/favorite', (req, res) => {
  if (!requireAuth(req, res)) return;
  const u = accounts.getUser(req.uid);
  const sid = String(req.body?.sid || '');
  if (!market.stocks.get(sid)) return res.json({ ok: false, error: '没有这只股票' });
  if (u.favorites.has(sid)) u.favorites.delete(sid); else u.favorites.add(sid);
  res.json({ ok: true, favorites: [...u.favorites] });
});

/* ── 积分绑定（银证转账）────────────────────────────────────────────── */
app.post('/api/wallet/grant', async (req, res) => {
  if (!requireAuth(req, res)) return;
  try {
    const { pass, sig } = req.query;
    const r = await wallet.enter(req.uid, pass || req.uid, sig, null, accounts);
    const u = accounts.getUser(req.uid);
    res.json({ ok: true, grantedNow: r.grantedNow, linked: r.linked, mainPts: r.mainPts, me: accounts.view(u, priceOf) });
  } catch (e) {
    res.status(502).json({ ok: false, error: '绑定主站失败：' + e.message + '（检查 STOCK2_KEY 与主站是否已部署 wallet 接口）' });
  }
});
app.post('/api/wallet/deposit', async (req, res) => {
  if (!requireAuth(req, res)) return;
  try {
    const { pass, sig } = req.query;
    const r = await wallet.deposit(req.uid, pass || req.uid, sig, Math.round(req.body?.amount || 0), accounts);
    res.json({ ok: true, ...r });
  } catch (e) { res.status(400).json({ ok: false, error: e.message }); }
});
app.post('/api/wallet/withdraw', async (req, res) => {
  if (!requireAuth(req, res)) return;
  try {
    const { pass, sig } = req.query;
    const r = await wallet.withdraw(req.uid, pass || req.uid, sig, Math.round(req.body?.amount || 0), accounts);
    res.json({ ok: true, ...r });
  } catch (e) { res.status(400).json({ ok: false, error: e.message }); }
});
app.post('/api/wallet/pts', async (req, res) => {
  try {
    const { pass, sig } = req.query;
    const pts = await wallet.queryMainPts(pass, sig);
    res.json({ ok: true, pts, enabled: wallet.enabled });
  } catch (e) { res.json({ ok: false, pts: null }); }
});

/* ── 龙虎榜（当日成交额 Top + 异动股）────────────────────────────────── */
/* 龙虎榜：当日实时成交额 Top（dragonTiger() 在日切时归档并清零） */
function dragonLive() {
  return Object.entries(matching.dayVolumeByUser)
    .map(([uid, amount]) => ({ uid, name: accounts.nameOf(uid), amount: Math.round(amount) }))
    .sort((a, b) => b.amount - a.amount).slice(0, cfg.LOTTERY_TOP);
}
app.get('/api/dragon', (req, res) => {
  const snap = market.snapshot();
  const movers = [...snap.stocks].filter(s => !s.halted)
    .sort((a, b) => Math.abs(b.chg) - Math.abs(a.chg)).slice(0, 6);
  res.json({ ok: true, day: market.day, users: dragonLive(), movers });
});

/* ── 页面 ──────────────────────────────────────────────────────────────── */
app.get('/stock', (req, res) => {
  res.sendFile(path.join(__dirname, 'public', 'stock.html'));
});
app.get('/', (req, res) => res.redirect('/stock'));

/* ── 全局 JSON 异常兜底：任何路由抛异常都回可读 500，不裸断连接 ────────── */
app.use((err, req, res, next) => {
  console.error('[stock2] 路由异常:', err);
  if (res.headersSent) return next(err);
  res.status(500).json({ ok: false, error: '子系统开小差了，请稍后再试（原因已记日志）' });
});

app.listen(cfg.PORT, () => {
  console.log(`[stock2] 模拟炒股子系统已启动: http://127.0.0.1:${cfg.PORT}/stock`);
  console.log(`[stock2] 主站绑定: ${cfg.MAIN_ENABLED ? cfg.MAIN_BASE : '已关闭（纯单机模拟盘）'} | 密钥: ${cfg.STOCK2_KEY.slice(0, 6)}… | 持久化: ${cfg.PERSIST ? '开' : '关'}`);
  console.log(`[stock2] 参数: TICK ${cfg.TICK_MS}ms × ${cfg.TICKS_PER_DAY} tick/交易日 · 初始资金 ${cfg.START_CASH} · 佣金 ${cfg.COMMISSION_RATE} 最低 ${cfg.COMMISSION_MIN} · 印花税 ${cfg.STAMP_TAX} · 涨跌停 ±${cfg.PRICE_LIMIT * 100}%`);
});
