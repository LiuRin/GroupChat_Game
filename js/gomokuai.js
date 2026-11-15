/* gomokuai.js — 五子棋·人机模式前端（2026-11-12 新增）
 * 与 js/gomoku.js（线上 PvP）并列的独立面板，共用 view-gomoku 的 gPanel 节点：
 * 大厅按钮「单挑 AI」经 gSetAIEntry hook 进来（boot.js 注入，避免 gomoku.js↔本文件循环 import），
 * 「回到对战大厅」经 gaiSetBack hook 回 renderGomoku（同样由 boot.js 注入）。
 * 画布绘制从 gomoku.js 逐字适配（棋盘口径一致：pad=边长5%、cell=(边长-2pad)/14、
 * board 1=黑 2=白）——两处 gDraw/gaiDraw 改坐标公式必须同改。
 * 依赖：core.js（$/esc/toastGrant）、store.js（S）、http.js（apiPost） */
import { $, esc, fmt, toastGrant, HARDSHIP_TIP } from './core.js';
import { confirmAction } from './ui.js';
import { S } from './store.js';
import { apiPost } from './http.js';

var BOOT_REFRESH = null;  // 结算后刷新顶栏积分，boot.js 注入 passBoot（gomoku.js 同款 hook）
function gaiSetBootRefresh(fn) { BOOT_REFRESH = fn || null; }
var BACK_ENTRY = null;    // 「回到对战大厅」，boot.js 注入 renderGomoku
function gaiSetBack(fn) { BACK_ENTRY = fn || null; }

/* 难度表与服务端 gq/games/gomoku_ai.py 的 DIFFS 对齐（pts=不押注赢分，bet=执黑押注倍数，
 * whiteMult=执白倍数覆盖；fixedColor=固定玩家执子；betClosed=押注暂关）。
 * 2026-11-13 简化版四档：D3=玩家执黑/AI 白/3 秒；D4=AI 固定执黑/玩家执白（时间≈饱和，
 * 难度来自先后手）；原 D5（12s/深算）已撤。 */
var WHITE_BOOST = 2;
var DIFFS = [
  { d: 1, name: '入门',   pts: 2,   bet: 0,  desc: '内置弱 AI，偶尔漏防，练手用' },
  { d: 2, name: '进阶',   pts: 5,   bet: 0,  desc: '会堵会赢，但还是好欺负' },
  { d: 3, name: '对手',   pts: 30,  bet: 5,  desc: '玩家执黑，引擎 3 秒一手——受过训练的水平，赢一把算战绩' },
  { d: 4, name: '必胜级', pts: 100, bet: 25, whiteMult: 50, fixedColor: 'white', betClosed: true,
    desc: 'AI 固定执黑（无禁手理论必胜面），你只能执白。掀翻它就是传说。押注暂不开放（按实测强度校准中）' }
];
function gaiWhitePts(cfg) { return (GAI_PREF.color === 'white' && cfg.bet) ? cfg.pts * WHITE_BOOST : cfg.pts; }
function gaiEffMult(cfg) {
  // 执白用 whiteMult 覆盖（D4 ×50），其余 bet 原值（D3 ×5）
  return (GAI_PREF.color === 'white' && cfg.whiteMult) ? cfg.whiteMult : cfg.bet;
}
var GAI = { token: null, view: null, pollTimer: null, key: '', prevStatus: '', lastOpts: null };
var GSIZE = 15;

function gaiLoadSession() {
  var s = null;
  try { s = JSON.parse(localStorage.getItem('gq-gomokuai') || 'null'); } catch (e) {}
  GAI.token = (s && s.token) ? String(s.token) : null;
}
function gaiSaveSession() {
  try { localStorage.setItem('gq-gomokuai', JSON.stringify({ token: GAI.token })); } catch (e) {}
}
function gaiClearSession() {
  GAI.token = null;
  try { localStorage.removeItem('gq-gomokuai'); } catch (e) {}
}
function gaiPost(url, body, cb) {
  apiPost(url, body)
    .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
    .then(function (res) { cb(res.ok ? null : (res.d.error || '出了点问题'), res.d); })
    .catch(function () { cb('连不上了，稍后再试'); });
}
function gaiStatus(msg, isErr) {
  var el = $('gaiStatus'); if (!el) return;
  el.textContent = msg || '';
  el.className = 'composer-status' + (isErr ? ' err' : (msg ? ' ok' : ''));
}

/* ---------- 本视图唯一入口（gomoku 大厅「单挑 AI」按钮 / boot.js 注入调用） ---------- */
function renderGomokuAI() {
  var p = $('gPanel'); if (!p) return;
  gaiLoadSession(); gaiStopPoll();
  if (GAI.token) { renderGaiGame(); return; }   // 有进行中的局：直接回牌桌
  renderGaiLobby();
}

/* ---------- 大厅：难度 / 执子 / 押注 ---------- */
var GAI_PREF = { diff: 1, color: 'black' };
function renderGaiLobby() {
  var p = $('gPanel');
  p.innerHTML = '<div class="section-title">五子棋 · 单挑 AI</div>'
    + '<p class="section-sub">五档难度同一张 15 路棋盘。难度 3 起可以押积分：押多少赢几倍（×2/×5/×25），输了押金归 AI；不押注打赢，就拿下面的固定奖励分。押注局中途退出或弃局视为认输，押金不退。</p>'
    + '<div class="g-lobby">'
    + '<div class="hint" style="display:block">选难度</div>'
    + '<div style="display:flex;gap:8px;flex-wrap:wrap" id="gaiDiffRow">'
    + DIFFS.map(function (x, i) {
        return '<button class="btn' + (GAI_PREF.diff === x.d ? ' primary' : '') + '" data-gai-d="' + x.d + '">'
          + x.d + ' ' + x.name + '</button>';
      }).join('')
    + '</div>'
    + '<div class="hint" style="display:block" id="gaiDiffDesc"></div>'
    + '<div id="gaiColorWrap"><div class="hint" style="display:block">执子</div>'
    + '<div style="display:flex;gap:8px">'
    + '<button class="btn' + (GAI_PREF.color === 'black' ? ' primary' : '') + '" data-gai-c="black">执黑先行</button>'
    + '<button class="btn' + (GAI_PREF.color === 'white' ? ' primary' : '') + '" data-gai-c="white">执白后行</button>'
    + '</div></div>'
    + '<div id="gaiFixedHint" class="hint" style="display:block" hidden><b>本档固定：AI 执黑先手，你执白</b></div>'
    + '<div id="gaiBetWrap"><div class="hint" style="display:block">押注（可选）</div>'
    + '<div class="g-form-row"><input id="gaiBet" inputmode="numeric" placeholder="0 = 不押注；押 10~100，5 的倍数">'
    + '</div>'
    + '<div class="hint" style="display:block">每天最多 3 局押注局。押注赢 = 拿回押金 + 押金×' + '<span id="gaiMult"></span>' + '（净赚）；平局退押金；输了押金不退。</div></div>'
    + '<div class="g-form-row"><button class="btn primary" id="gaiStart">开始对局 →</button></div>'
    + '<div class="g-form-row"><button class="btn ghost" id="gaiBack">← 回到对战大厅</button></div>'
    + '<div class="composer-status" id="gaiStatus"></div>'
    + '</div>';
  gaiBindLobby();
}
function gaiBindLobby() {
  Array.prototype.forEach.call(document.querySelectorAll('[data-gai-d]'), function (btn) {
    btn.onclick = function () {
      GAI_PREF.diff = parseInt(btn.getAttribute('data-gai-d'), 10);
      renderGaiLobby();
    };
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-gai-c]'), function (btn) {
    btn.onclick = function () { GAI_PREF.color = btn.getAttribute('data-gai-c'); renderGaiLobby(); };
  });
  var cfg = DIFFS[GAI_PREF.diff - 1];
  var desc = $('gaiDiffDesc');
  function gaiRefreshDesc() {
    var rewardLine = '不押注打赢 <b>+' + gaiWhitePts(cfg) + '</b> 分';
    var betLine;
    if (!cfg.bet) betLine = '不可押注' + (GAI_PREF.color === 'white' ? '（低两档执白不加成）' : '');
    else if (cfg.betClosed) betLine = '<b>押注校准中，暂不开放</b>（白打工局照常）';
    else {
      betLine = '押注赢翻 <b>×' + gaiEffMult(cfg) + '</b>（押 50 赢一把净赚 ' + (50 * gaiEffMult(cfg)) + '）'
        + (GAI_PREF.color === 'white'
          ? (cfg.whiteMult ? '——白局难得多，头奖独立标定' : '——执白难一档，奖励也翻倍')
          : '');
    }
    desc.innerHTML = '<b>' + esc(cfg.name) + '</b>：' + esc(cfg.desc)
      + ' · ' + rewardLine + ' · ' + betLine;
  }
  if (desc) gaiRefreshDesc();
  // D4 固定执子：隐藏执子选择，换成固定提示
  var cw = $('gaiColorWrap'); if (cw) cw.hidden = !!cfg.fixedColor;
  var fh = $('gaiFixedHint'); if (fh) fh.hidden = !cfg.fixedColor;
  var mult = $('gaiMult'); if (mult) mult.textContent = String(gaiEffMult(cfg));
  // 押注暂关时整块隐藏（desc 里已写"校准中"），避免玩家白输一通被 400
  var bw = $('gaiBetWrap'); if (bw) bw.hidden = !cfg.bet || !!cfg.betClosed;
  var st = $('gaiStart'); if (st) st.onclick = gaiStart;
  var bk = $('gaiBack'); if (bk) bk.onclick = function () { if (BACK_ENTRY) BACK_ENTRY(); };
}
var GAI_BUSY = false;
function gaiStart() {
  if (GAI_BUSY) return;
  GAI_BUSY = true;
  var bet = 0;
  var inp = $('gaiBet');
  if (inp && inp.value.trim()) bet = parseInt(inp.value.trim(), 10) || 0;
  var cfg = DIFFS[GAI_PREF.diff - 1];
  var opts = { diff: GAI_PREF.diff,
               color: cfg.fixedColor || GAI_PREF.color,   // D4 固定执白，服务端也会归一
               bet: bet,
               name: (S.PASS && S.PASS.authed && S.PASS.name) ? S.PASS.name : '无名氏',
               pass: S.PASS && S.PASS.id, sig: S.PASS && S.PASS.sig };
  gaiPost('/api/gomokuai/new', opts, function (err, d) {
    GAI_BUSY = false;
    if (err) { gaiStatus(err, true); return; }
    GAI.lastOpts = opts;
    GAI.token = d.token; gaiSaveSession();
    GAI.key = ''; GAI.prevStatus = '';
    renderGaiGame();
    gaiApply(d.state);
    if (bet) gaiStatus('押注 ' + bet + ' 分已托管。赢了翻倍，中途跑路算认输。');
  });
}

/* ---------- 对局屏 ---------- */
function renderGaiGame() {
  var p = $('gPanel');
  p.innerHTML = '<div class="g-topbar" id="gaiTop"></div>'
    + '<div class="g-board-wrap" id="gaiBoardWrap"><canvas id="gaiBoard"></canvas></div>'
    + '<div class="g-actions" id="gaiActions"></div>'
    + '<div class="composer-status" id="gaiStatus"></div>';
  $('gaiBoard').addEventListener('click', gaiTap);
  GAI.key = ''; GAI.prevStatus = '';
  gaiSetupCanvas();
  gaiFetchState();
  gaiStartPoll();
}
function gaiRenderTop() {
  var st = GAI.view, el = $('gaiTop'); if (!st || !el) return;
  var over = st.status === 'over';
  var txt;
  if (over) {
    var r = st.result || {};
    if (r.outcome === 'void') txt = 'AI 引擎故障，本局作废 · 押金已退还' + (r.comp ? ' · 补偿 +' + r.comp : '');
    else if (r.outcome === 'win') txt = '你赢了！' + (r.gain ? ' +' + fmt(r.gain) + ' 分' : '');
    else if (r.outcome === 'draw') txt = '满盘平局' + (st.bet ? ' · 押金已退' : '');
    else txt = '你输了，再来一手？';
    if (r.betChg > 0) txt += ' · 押注 +' + r.betChg;
    else if (r.betChg < 0) txt += ' · 押注 ' + r.betChg;
  } else if (st.aiThinking) {
    txt = 'AI 正在想…' + (st.diff === 4 ? '（必胜级一手要想 3 秒）' : '');
  } else if (st.turn === st.color) {
    txt = '轮到你落子';
  } else {
    txt = '等 AI 落子…';
  }
  el.innerHTML = '<div class="g-roomline"><span class="tag">AI</span><b>' + esc(st.diffName)
    + '</b><span class="hint">难度 ' + st.diff + ' · 你执' + (st.color === 'black' ? '黑(先手)' : '白(后手)')
    + (st.fixedColor ? ' · 固定执子' : '')
    + (st.bet ? ' · 押注 ' + st.bet + ' 分' : '') + '</span></div>'
    + '<div class="g-players">'
    /* 座位芯片 = 实色棋子圆点 + 文字双保险（●/○ 字符在深色主题渲染成浅色、
       纯色圆点在深芯片上像空圈，都出过"我是白"的误读，2026-11-13 报障）。
       文字按执子方向动态写，执黑座永远是"执黑"语义。 */
    + '<span class="g-p' + (st.turn === 'black' && !over ? ' act' : '') + '">'
    + '<span style="display:inline-block;width:12px;height:12px;border-radius:50%;'
      + 'background:#111826;border:2px solid #DDE6F0;vertical-align:-2px"></span>'
    + '<span>' + (st.color === 'black' ? '你 · 执黑' : 'AI · 执黑') + '</span></span>'
    + '<span class="g-vs">VS</span>'
    + '<span class="g-p' + (st.turn === 'white' && !over ? ' act' : '') + '">'
    + '<span style="display:inline-block;width:12px;height:12px;border-radius:50%;'
      + 'background:#E9EFF6;border:2px solid #8FA3BC;vertical-align:-2px"></span>'
    + '<span>' + (st.color === 'white' ? '你 · 执白' : 'AI · 执白') + '</span></span></div>'
    + '<div class="g-turn' + (st.turn === st.color && !over ? ' hot' : '') + ' ' + (over ? 'over' : '') + '">'
    + esc(txt) + '</div>';
}
function gaiRenderActions() {
  var st = GAI.view, el = $('gaiActions'); if (!st || !el) return;
  var h = '';
  if (st.status === 'over') {
    h += '<button class="btn primary" data-gai="again">再来一局 →</button>';
  } else {
    h += '<button class="btn ghost small" data-gai="resign">投降</button>';
  }
  h += '<button class="btn ghost small" data-gai="back">回到对战大厅</button>';
  el.innerHTML = h;
  Array.prototype.forEach.call(el.querySelectorAll('[data-gai]'), function (btn) {
    var act = btn.getAttribute('data-gai');
    btn.onclick = function () {
      if (act === 'again') gaiAgain();
      else if (act === 'resign') gaiResign();
      else if (act === 'back') gaiLeaveBoard();
    };
  });
}
/* apply 是唯一「服务端 → 页面」入口，差量逻辑与 gomoku.js 的 gApply 同款 */
function gaiApply(st) {
  if (!st) return;
  GAI.view = st;
  var boardKey = JSON.stringify([st.board, st.last, st.winline, st.status, st.aiThinking, st.turn,
                                 st.result && st.result.outcome, st.color, st.bet, st.diff]);
  if (boardKey !== GAI.key) {
    var wasPlaying = GAI.prevStatus === 'playing';
    GAI.key = boardKey;
    gaiDraw();
    gaiRenderTop(); gaiRenderActions();
    if (wasPlaying && st.status === 'over') {
      var r = st.result || {};
      var total = (r.gain || 0) + (r.betChg > 0 ? r.betChg : 0);
      if (r.outcome === 'void') {          // 作废局动了 pts（补偿），顶栏也要刷
        if (BOOT_REFRESH) BOOT_REFRESH();
        gaiStatus('AI 引擎出了点故障，本局作废，押金已原路退还' + (r.comp ? ('、补偿 +' + r.comp) : '') + '（不计战绩）', true);
      } else {
        if (total > 0 && BOOT_REFRESH) BOOT_REFRESH();
        if (total > 0) toastGrant(total, '五子棋AI', r.hardship);
        if (r.hardship) gaiStatus(HARDSHIP_TIP, false);
      }
    }
    GAI.prevStatus = st.status;
  }
}
/* 画布：与 gomoku.js gDraw 同口径（改坐标公式两处必须同改） */
function gaiSetupCanvas() {
  var cv = $('gaiBoard'), wrap = $('gaiBoardWrap'); if (!cv || !wrap) return;
  var css = Math.min(wrap.clientWidth, 560);
  var dpr = window.devicePixelRatio || 1;
  cv.style.width = css + 'px'; cv.style.height = css + 'px';
  cv.width = Math.round(css * dpr); cv.height = Math.round(css * dpr);
  GAI.px = css;
  GAI.ctx = cv.getContext('2d');
  GAI.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  gaiDraw();
}
function gaiDraw() {
  var ctx = GAI.ctx, st = GAI.view; if (!ctx) return;
  var n = GSIZE, s = GAI.px, pad = s * 0.05, cell = (s - 2 * pad) / (n - 1), r, c, i;
  ctx.clearRect(0, 0, s, s);
  ctx.fillStyle = '#0F1520'; ctx.fillRect(0, 0, s, s);
  ctx.strokeStyle = 'rgba(156,174,194,.22)'; ctx.lineWidth = 1;
  for (i = 0; i < n; i++) {
    ctx.beginPath(); ctx.moveTo(pad + i * cell, pad + .5); ctx.lineTo(pad + i * cell, s - pad + .5); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(pad + .5, pad + i * cell); ctx.lineTo(s - pad + .5, pad + i * cell); ctx.stroke();
  }
  ctx.strokeStyle = 'rgba(156,174,194,.45)';
  ctx.strokeRect(pad, pad, (n - 1) * cell, (n - 1) * cell);
  ctx.fillStyle = 'rgba(156,174,194,.55)';
  [[3, 3], [3, 11], [11, 3], [11, 11], [7, 7]].forEach(function (pt) {
    ctx.beginPath(); ctx.arc(pad + pt[1] * cell, pad + pt[0] * cell, 2.2, 0, 7); ctx.fill();
  });
  if (!st) return;
  for (r = 0; r < n; r++) for (c = 0; c < n; c++) {
    var v = st.board[r][c]; if (!v) continue;
    var x = pad + c * cell, y = pad + r * cell, rad = cell * 0.44;
    ctx.beginPath(); ctx.arc(x, y, rad, 0, 7);
    if (v === 1) { ctx.fillStyle = '#111826'; ctx.fill(); ctx.lineWidth = 1.5; ctx.strokeStyle = 'rgba(234,241,248,.7)'; ctx.stroke(); }
    else { ctx.fillStyle = '#E9EFF6'; ctx.fill(); ctx.lineWidth = 1; ctx.strokeStyle = 'rgba(11,15,23,.45)'; ctx.stroke(); }
    /* 己方子加青色外环：黑子在深棋盘上太低调，玩家曾把自己的子当成空气、
       把顶着"最后一手"标记的 AI 白子当成自己的（2026-11-13 报障） */
    if (v === (st.color === 'black' ? 1 : 2)) {
      ctx.beginPath(); ctx.arc(x, y, rad + 2.5, 0, 7);
      ctx.strokeStyle = 'rgba(125,211,252,.9)'; ctx.lineWidth = 2; ctx.stroke();
    }
  }
  if (st.last && st.status !== 'over') {
    ctx.beginPath();
    ctx.arc(pad + st.last[1] * cell, pad + st.last[0] * cell, Math.max(2.5, cell * 0.15), 0, 7);
    ctx.fillStyle = '#F2B544'; ctx.fill();
  }
  if (st.winline && st.winline.length > 1) {
    var a = st.winline[0], b = st.winline[st.winline.length - 1];
    ctx.strokeStyle = '#F2B544'; ctx.lineWidth = Math.max(2, cell * 0.09); ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.moveTo(pad + a[1] * cell, pad + a[0] * cell); ctx.lineTo(pad + b[1] * cell, pad + b[0] * cell); ctx.stroke();
  }
}
function gaiTap(e) {
  var st = GAI.view, cv = $('gaiBoard');
  if (!st || !cv) return;
  if (st.status === 'over') { gaiStatus('这局结束了，可以再来一局'); return; }
  if (st.turn !== st.color) { gaiStatus(st.aiThinking ? 'AI 正在想，稍等它落完' : '还没轮到你'); return; }
  var rect = cv.getBoundingClientRect();
  var s = GAI.px, pad = s * 0.05, cell = (s - 2 * pad) / (GSIZE - 1);
  var c = Math.round((e.clientX - rect.left - pad) / cell), r = Math.round((e.clientY - rect.top - pad) / cell);
  if (r < 0 || r >= GSIZE || c < 0 || c >= GSIZE) return;
  gaiStatus('');
  gaiPost('/api/gomokuai/move', { token: GAI.token, r: r, c: c }, function (err, d) {
    if (err) { gaiStatus(err, true); return; }
    gaiApply(d.state);
  });
}
function gaiResign() {
  /* 2026-11-15：押注局投降 = 押金不退，必须把后果写进确认文案（DESIGN §7.2）。 */
  var bet = GAI.token ? (GAI.lastOpts && GAI.lastOpts.bet) : 0;
  confirmAction({
    title: '投降这局？', danger: true,
    body: bet
      ? '这局按认输结算，托管的押注 ' + bet + ' 分不退（平局才退押金）。'
      : '这局按认输结算，不发本局奖励。',
    okText: '投降并判负', failText: '没投成，稍后再试',
    onConfirm: function () {
      return new Promise(function (resolve, reject) {
        gaiPost('/api/gomokuai/resign', { token: GAI.token }, function (err, d) {
          if (err) { reject(new Error(err)); return; }
          gaiApply(d.state); resolve(true);
        });
      });
    }
  });
}
function gaiAgain() {
  if (!GAI.lastOpts) { renderGaiLobby(); return; }
  gaiClearSession();                 // 旧局 token 作废，用同参数重开
  var opts = GAI.lastOpts;
  gaiPost('/api/gomokuai/new', opts, function (err, d) {
    if (err) { gaiClearSession(); renderGaiLobby(); gaiStatus(err, true); return; }
    GAI.token = d.token; gaiSaveSession();
    GAI.key = ''; GAI.prevStatus = '';
    renderGaiGame();
    gaiApply(d.state);
    if (opts.bet) gaiStatus('押注 ' + opts.bet + ' 分已托管。');
  });
}
function gaiLeaveBoard() {
  gaiStopPoll();
  gaiClearSession();                 // 进行中的局留在服务端（3h TTL），回来能续
  renderGaiLobby();
}

/* ---------- 轮询（1.5s 一拍，同 gomoku；AI 落子靠轮询刷新进来） ---------- */
function gaiStartPoll() {
  gaiStopPoll();
  GAI.pollTimer = setInterval(function () {
    if (S.view !== 'gomoku' || document.hidden) return;
    gaiFetchState(true);
  }, 1500);
}
function gaiStopPoll() { if (GAI.pollTimer) { clearInterval(GAI.pollTimer); GAI.pollTimer = null; } }
function gaiFetchState(quiet) {
  if (!GAI.token) return;
  fetch('/api/gomokuai/state?token=' + encodeURIComponent(GAI.token))
    .then(function (r) {
      if (r.status === 404) throw { gone: true };
      return r.json();
    })
    .then(function (d) { gaiApply(d.state); })
    .catch(function (e) {
      if (e && e.gone) {
        gaiClearSession(); renderGaiLobby();
        gaiStatus('上次的 AI 对局已经过期了（押注局过期按认输算）', true);
        return;
      }
      if (!quiet) gaiStatus('连不上了，稍后再试', true);
    });
}

export { renderGomokuAI, gaiStopPoll, gaiSetBack, gaiSetBootRefresh };
