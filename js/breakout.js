/* breakout.js — 弹球消砖块前端（Canvas 物理 + 三难度 + 服务端重算结算）
 * 参照 mines.js 的单人局骨架：无房间轮询，服务端只在 new/end 两拍；
 * 分数公式在服务端（breakout._recalc），前端显示的同款公式只为实时反馈，
 * 结算以服务端重算为准——前端只上报计数（消砖数/连击/剩命/用时）。
 * 依赖：core.js（$/esc）、store.js（S）、room.js（roomStatus/loadLeaderboard/ptsSet）、solo.js（soloPost） */
import { $, esc } from './core.js';
import { S } from './store.js';
import { roomStatus, loadLeaderboard, ptsSet } from './room.js';
import { soloPost } from './solo.js';

var BK = {
  tok: null, diff: null, params: null,
  running: false, done: true,
  // 球/板/砖
  ball: null, paddle: null, bricks: [],
  score: 0, bricksN: 0, bricksH: 0, combo: 0, maxCombo: 0,
  lives: 0, t0: 0, raf: 0, last: 0,
  // 输入
  mouseX: null, keys: { left: false, right: false },
  paused: false, W: 720, H: 520,
};

/* ── 渲染壳（难度选择 / 结算卡 / 榜） ─────────────────────────── */
function bkHead() {
  return '<div class="section-title">弹球消砖块 · 破壁工坊</div>'
    + '<div class="hint" style="display:block">鼠标 / ←→ / 触屏拖动控制挡板；一次挡板反弹间连消越多，连击奖励越高（封顶 100）。'
    + '通关定额发分：悠闲 5 / 标准 10 / 疯狂 15 · 分数进三难度独立榜。模拟：分数服务端重算，刷分器无效。</div>';
}

function bkDiffCards() {
  var ds = [
    { d: 'easy',   no: '01', name: '悠闲', desc: '7×5 全普通砖 · 球速 250 · 板宽 130 · 5 命', acc: '练手感，冲 1100 满配' },
    { d: 'normal', no: '02', name: '标准', desc: '9×6 顶排硬砖 · 球速 330 · 板宽 95 · 3 命', acc: '500 通关奖 + 破壁挑战' },
    { d: 'hard',   no: '03', name: '疯狂', desc: '11×7 双排硬砖 · 球速 430 · 板宽 72 · 3 命', acc: '1000 通关奖 · 2000 分成就是它' },
  ];
  return '<div class="bk-cards">' + ds.map(function (c) {
    return '<button type="button" class="bk-card" data-bkdiff="' + c.d + '">'
      + '<span class="module-no">' + c.no + ' / ' + c.name + '</span>'
      + '<span class="bk-card-name">' + c.name + '</span>'
      + '<span class="bk-card-desc">' + c.desc + '</span>'
      + '<span class="bk-card-acc">' + c.acc + '</span></button>';
  }).join('') + '</div>';
}

function bkLbTabs() {
  return '<div class="sk2-tabs" style="margin-top:14px">'
    + '<button class="sk2-tab sel" data-bklb="easy">悠闲榜</button>'
    + '<button class="sk2-tab" data-bklb="normal">标准榜</button>'
    + '<button class="sk2-tab" data-bklb="hard">疯狂榜</button>'
    + '</div><div id="bknRows" class="d-list"></div>';
}

function bkSide() {
  /* 个人最高分在结算卡里展示（end 回 best/isBest），榜上可查排名——侧栏放玩法要点，避免多打一次档案接口 */
  return '<div class="bk-side"><div class="tbl-log-h">玩法要点</div>'
    + '<div class="d-item"><b>连击</b><span class="text-xs">一次挡板反弹间连消，每级 +5 封顶 +100</span></div>'
    + '<div class="d-item"><b>硬砖</b><span class="text-xs">高分行两击才碎，单砖 20 分</span></div>'
    + '<div class="d-item"><b>通关奖</b><span class="text-xs">悠闲 200 · 标准 500 · 疯狂 1000</span></div>'
    + '<div class="d-item"><b>剩命奖</b><span class="text-xs">通关时每条命 +100</span></div>'
    + '<div class="d-item"><b>防伪</b><span class="text-xs">分数由服务端按计数重算，虚报只算辛苦局</span></div>'
    + '<div class="hint" style="display:block;margin-top:6px">发分定额制：悠闲 5 / 标准 10 / 疯狂 15，R2 曲线自动衰减；失败 100 分以上给 1 分辛苦费。</div>'
    + '</div>';
}

function bkRenderShell() {
  var p = $('breakoutPanel');
  if (!p) return;
  p.innerHTML = '<div id="breakoutStatus" class="composer-status"></div>'
    + '<div id="breakoutGame">' + bkHead()
    + '<div class="bk-cols"><div class="bk-main">'
    + bkDiffCards()
    + '<div id="bkStageWrap" hidden><canvas id="bkStage" width="720" height="520"></canvas>'
    + '<div class="bk-hudrow"><span id="bkHudScore" class="mono">0 分</span>'
    + '<span id="bkHudCombo" class="mono"></span>'
    + '<span id="bkHudLives" class="mono"></span>'
    + '<button class="sk2-mini" data-bkact="pause">暂停(P)</button>'
    + '<button class="sk2-mini" data-bkact="quit">弃局</button></div></div>'
    + '<div id="bkOver" hidden></div>'
    + bkLbTabs()
    + '</div>' + bkSide() + '</div></div>';
  bkBindShell();
  bkLoadLb('easy');
}

function bkLoadLb(diff) {
  loadLeaderboard('bkn&diff=' + diff, 'bknRows', function (x) {
    var rate = x.rate != null ? ' · 胜率 ' + x.rate + '%' : '';
    return '<div class="d-item"><b>' + esc(x.name) + '</b><span class="mono">'
      + x.score + ' 分</span><span class="mono text-xs">' + (x.tier || '') + rate + '</span></div>';
  });
}

function bkBindShell() {
  Array.prototype.forEach.call(document.querySelectorAll('[data-bkdiff]'), function (b) {
    b.onclick = function () { bkStart(b.getAttribute('data-bkdiff')); };
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-bklb]'), function (b) {
    b.onclick = function () {
      Array.prototype.forEach.call(document.querySelectorAll('[data-bklb]'), function (x) { x.classList.remove('sel'); });
      b.classList.add('sel');
      bkLoadLb(b.getAttribute('data-bklb'));
    };
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-bkact]'), function (b) {
    var act = b.getAttribute('data-bkact');
    b.onclick = function () {
      if (act === 'pause') bkTogglePause();
      if (act === 'quit') bkQuit();
    };
  });
}

/* ── 开局 ─────────────────────────────────────────────────────── */
function bkStart(diff) {
  if (BK.running) return;
  if (!S.PASS || !S.PASS.id) { roomStatus('breakoutStatus', '登录后才能开局（游客无计分）', true); return; }
  soloPost('/api/breakout/new', { diff: diff }, function (err, d) {
    if (err || !d || !d.ok) { roomStatus('breakoutStatus', (d && d.error) || '开局失败，稍后再试', true); return; }
    BK.tok = d.token; BK.diff = d.diff; BK.params = d;
    BK.score = 0; BK.bricksN = 0; BK.bricksH = 0; BK.combo = 0; BK.maxCombo = 0;
    BK.lives = d.lives; BK.done = false; BK.paused = false; BK.t0 = Date.now();
    bkInitField(d);
    $('bkStageWrap').hidden = false;
    $('bkOver').hidden = true;
    Array.prototype.forEach.call(document.querySelectorAll('[data-bkdiff]'), function (b) { b.disabled = true; });
    bkHud();
    roomStatus('breakoutStatus', ({ easy: '悠闲', normal: '标准', hard: '疯狂' })[d.diff] + '局开始——球发出前有 1 秒准备', 'ok');
    BK.running = true;
    bkLoop();
  });
}

function bkInitField(d) {
  var W = BK.W, H = BK.H;
  var cols = d.cols, rows = d.rows;
  var marginX = 24, topY = 56, gap = 6;
  var bw = (W - marginX * 2 - gap * (cols - 1)) / cols;
  var bh = 22;
  BK.bricks = [];
  for (var r = 0; r < rows; r++) {
    for (var c = 0; c < cols; c++) {
      var hard = r < d.hardRows;
      BK.bricks.push({
        x: marginX + c * (bw + gap), y: topY + r * (bh + gap),
        w: bw, h: bh, hard: hard, hp: hard ? 2 : 1, alive: true,
      });
    }
  }
  BK.paddle = { x: W / 2, w: d.paddle, h: 12, y: H - 34 };
  BK.ball = { x: W / 2, y: BK.paddle.y - 14, r: 7, vx: 0, vy: 0, stuck: true };
}

/* 球贴在挡板上，点击/空格发球 */
function bkLaunch() {
  var b = BK.ball;
  if (!b.stuck) return;
  var sp = BK.params.speed;
  var ang = (-60 + Math.random() * 60) * Math.PI / 180;   // -60°~0° 上半扇形
  b.vx = sp * Math.sin(ang) * (Math.random() < 0.5 ? -1 : 1) * 0.6 + (Math.random() - 0.5) * sp * 0.2;
  b.vy = -Math.abs(sp * Math.cos(ang));
  var norm = Math.hypot(b.vx, b.vy);
  b.vx = b.vx / norm * sp; b.vy = b.vy / norm * sp;
  b.stuck = false;
}

/* ── 主循环 ───────────────────────────────────────────────────── */
function bkLoop() {
  BK.last = performance.now();
  cancelAnimationFrame(BK.raf);
  clearInterval(BK.siv);
  var step = function (now) {
    if (!BK.running) return;
    var dt = Math.min(0.032, (now - BK.last) / 1000);
    BK.last = now;
    if (!BK.paused && !BK.done) bkTick(dt);
    bkDraw();
    BK.raf = requestAnimationFrame(step);
  };
  BK.raf = requestAnimationFrame(step);
  /* rAF 兜底驱动：嵌入式 webview（群友的桌面壳）/ 后台 tab 会把 rAF 节流甚至
   * 完全停发（本地 IAB 实测 1.5s 零帧）——16ms setInterval 盯着 BK.last，
   * rAF 活着时它看到间隔 <30ms 就退位；rAF 停摆时它接手（dt 钳 0.032 防跳变）。 */
  BK.siv = setInterval(function () {
    var now = performance.now();
    if (!BK.running || now - BK.last < 30) return;
    step(now);
  }, 16);
}

function bkTick(dt) {
  var b = BK.ball, p = BK.paddle, W = BK.W, H = BK.H;
  // 挡板：鼠标优先，键盘兜底
  if (BK.mouseX != null) {
    p.x = Math.max(p.w / 2, Math.min(W - p.w / 2, BK.mouseX));
  } else {
    var pv = 420 * dt;
    if (BK.keys.left) p.x = Math.max(p.w / 2, p.x - pv);
    if (BK.keys.right) p.x = Math.min(W - p.w / 2, p.x + pv);
  }
  if (b.stuck) { b.x = p.x; b.y = p.y - b.r - 6; return; }
  // 子步防穿透：速度快时拆多步
  var steps = Math.max(1, Math.ceil(Math.hypot(b.vx, b.vy) * dt / 6));
  var sdt = dt / steps;
  for (var i = 0; i < steps; i++) {
    b.x += b.vx * sdt; b.y += b.vy * sdt;
    // 墙
    if (b.x - b.r < 0) { b.x = b.r; b.vx = Math.abs(b.vx); }
    if (b.x + b.r > W) { b.x = W - b.r; b.vx = -Math.abs(b.vx); }
    if (b.y - b.r < 0) { b.y = b.r; b.vy = Math.abs(b.vy); }
    // 挡板
    if (b.vy > 0 && b.y + b.r >= p.y && b.y + b.r <= p.y + p.h + 8
        && b.x >= p.x - p.w / 2 - b.r && b.x <= p.x + p.w / 2 + b.r) {
      b.y = p.y - b.r;
      var hit = (b.x - p.x) / (p.w / 2);            // -1..1
      var sp = Math.hypot(b.vx, b.vy) || BK.params.speed;
      var ang = hit * 1.05;                          // 最大 ~60°
      b.vx = sp * Math.sin(ang);
      b.vy = -Math.abs(sp * Math.cos(ang));
      BK.combo = 0;                                  // 碰板重置连击
    }
    // 砖（圆-AABB 最近点法）
    for (var k = 0; k < BK.bricks.length; k++) {
      var br = BK.bricks[k];
      if (!br.alive) continue;
      var cx = Math.max(br.x, Math.min(b.x, br.x + br.w));
      var cy = Math.max(br.y, Math.min(b.y, br.y + br.h));
      var dx = b.x - cx, dy = b.y - cy;
      if (dx * dx + dy * dy <= b.r * b.r) {
        br.hp--;
        if (br.hp <= 0) {
          br.alive = false;
          if (br.hard) BK.bricksH++; else BK.bricksN++;
          BK.combo++;
          if (BK.combo > BK.maxCombo) BK.maxCombo = BK.combo;
        } else {
          br.cracked = true;                          // 硬砖第一击：裂纹
        }
        // 反射：按命中面法线（比较穿透深度，简易但够用）
        var overlapX = b.r + br.w / 2 - Math.abs(b.x - (br.x + br.w / 2));
        var overlapY = b.r + br.h / 2 - Math.abs(b.y - (br.y + br.h / 2));
        if (overlapX < overlapY) b.vx = -b.vx; else b.vy = -b.vy;
        bkHud();
        break;
      }
    }
    // 掉落
    if (b.y - b.r > H) {
      BK.lives--;
      BK.combo = 0;
      bkHud();
      if (BK.lives <= 0) { bkFinish(false); return; }
      b.stuck = true;
      break;
    }
  }
  // 通关判定
  if (BK.bricks.every(function (br) { return !br.alive; })) { bkFinish(true); return; }
}

function bkHud() {
  var score = bkLocalScore();
  var el = $('bkHudScore'); if (el) el.textContent = score + ' 分';
  var c = $('bkHudCombo'); if (c) c.textContent = BK.combo > 1 ? '连击 ×' + BK.combo : '';
  var l = $('bkHudLives'); if (l) l.textContent = '♥'.repeat(Math.max(0, BK.lives)) || '最后一球';
}

/* 前端显示公式 = 服务端 _recalc 同款（结算以服务端为准） */
function bkLocalScore() {
  var d = BK.params || {};
  var s = BK.bricksN * (d.brickPtsN || 10) + BK.bricksH * (d.brickPtsH || 20)
    + Math.min(BK.maxCombo * (d.comboBonus || 5), d.comboCap || 100);
  return s;
}

/* ── 结算 ─────────────────────────────────────────────────────── */
function bkFinish(cleared) {
  BK.running = false; BK.done = true;
  cancelAnimationFrame(BK.raf);
  var secs = Math.max(0.1, (Date.now() - BK.t0) / 1000);
  var body = {
    token: BK.tok, bricksN: BK.bricksN, bricksH: BK.bricksH,
    maxCombo: BK.maxCombo, livesLeft: Math.max(0, BK.lives),
    secs: secs, cleared: cleared,
  };
  BK.tok = null;
  soloPost('/api/breakout/end', body, function (err, d) {
    var box = $('bkOver');
    Array.prototype.forEach.call(document.querySelectorAll('[data-bkdiff]'), function (b) { b.disabled = false; });
    if (err || !d || !d.ok) {
      if (box) box.hidden = false,
        box.innerHTML = '<div class="hint" style="display:block">' + esc((d && d.error) || '结算失败，成绩未记录')
          + ' · 可点难度卡重新开局，或稍后重试。</div>';
      roomStatus('breakoutStatus', (d && d.error) || '结算失败', true);
      return;
    }
    ptsSet(d.pts);
    var achHtml = (d.achNew || []).length
      ? '<div class="bk-ach">🏅 解锁成就：' + d.achNew.map(esc).join('、') + '</div>' : '';
    if (box) {
      box.hidden = false;
      box.innerHTML = '<div class="bk-overcard' + (d.cleared ? ' win' : '') + '">'
        + '<b>' + (d.dirty ? '⚠ 判定为异常局' : (d.cleared ? '🎉 通关！' : '球用完了')) + '</b>'
        + '<div class="bk-overscore mono">' + d.score + ' 分</div>'
        + '<div class="text-xs">' + ({ easy: '悠闲', normal: '标准', hard: '疯狂' })[BK.diff]
        + ' · ' + d.secs + 's · 段位「' + esc(d.tier) + '」'
        + (d.isBest ? ' · <b class="up">个人新高！</b>' : '') + '</div>'
        + '<div class="bk-overgain">' + (d.gain > 0 ? '积分 +' + d.gain + (d.hardship ? '（衰减档辛苦分）' : '') : '积分 +0（次数墙/衰减档）') + '</div>'
        + achHtml + '</div>';
    }
    roomStatus('breakoutStatus', '本局 ' + d.score + ' 分' + (d.gain > 0 ? '，积分 +' + d.gain : ''), d.cleared ? 'ok' : true);
    bkRefreshSide();
    bkLoadLb(BK.diff);
  });
}

function bkRefreshSide() {
  // 轻刷新侧栏战绩：读 boot 全量档案太重，直接打 boot 接口的 st 太贵——
  // 这里用 ptsSet 已刷顶栏；侧栏数字在下次进视图时 bkRenderShell 重读。留空占位。
}

function bkQuit() {
  if (!BK.running) return;
  bkFinish(false);
}

function bkTogglePause() {
  BK.paused = !BK.paused;
  var b = document.querySelector('[data-bkact="pause"]');
  if (b) b.textContent = BK.paused ? '继续(P)' : '暂停(P)';
}

/* ── 输入 ─────────────────────────────────────────────────────── */
function bkBindStage() {
  var cv = $('bkStage');
  if (!cv) return;
  cv.addEventListener('mousemove', function (e) {
    var r = cv.getBoundingClientRect();
    BK.mouseX = (e.clientX - r.left) * (BK.W / r.width);
  });
  cv.addEventListener('mouseleave', function () { BK.mouseX = null; });
  cv.addEventListener('touchmove', function (e) {
    var r = cv.getBoundingClientRect();
    BK.mouseX = (e.touches[0].clientX - r.left) * (BK.W / r.width);
    e.preventDefault();
  }, { passive: false });
  cv.addEventListener('touchstart', function (e) {
    bkLaunch(); e.preventDefault();
  }, { passive: false });
  cv.addEventListener('mousedown', function () { bkLaunch(); });
  window.addEventListener('keydown', bkKey);
  window.addEventListener('keyup', bkKeyUp);
}
function bkKey(e) {
  if (S.view !== 'breakout') return;
  if (e.key === 'ArrowLeft') { BK.keys.left = true; BK.mouseX = null; }
  if (e.key === 'ArrowRight') { BK.keys.right = true; BK.mouseX = null; }
  if (e.key === ' ' || e.key === 'ArrowUp') { bkLaunch(); e.preventDefault(); }
  if (e.key === 'p' || e.key === 'P') bkTogglePause();
}
function bkKeyUp(e) {
  if (e.key === 'ArrowLeft') BK.keys.left = false;
  if (e.key === 'ArrowRight') BK.keys.right = false;
}

/* ── 画面 ─────────────────────────────────────────────────────── */
function bkDraw() {
  var cv = $('bkStage'); if (!cv) return;
  var ctx = cv.getContext('2d');
  var W = BK.W, H = BK.H;
  ctx.clearRect(0, 0, W, H);
  // 背景：中心微亮的暗角，给纯黑场地一点纵深（2026-11-16 视觉批）
  var bgg = ctx.createRadialGradient(W/2, H*0.42, H*0.05, W/2, H*0.5, W*0.72);
  bgg.addColorStop(0, '#111A27'); bgg.addColorStop(1, '#080C13');
  ctx.fillStyle = bgg; ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = 'rgba(255,255,255,.06)';
  ctx.strokeRect(0.5, 0.5, W - 1, H - 1);
  // 砖：倒角 + 顶部内高光，从直角色块变成有厚度的块
  for (var i = 0; i < BK.bricks.length; i++) {
    var br = BK.bricks[i];
    if (!br.alive) continue;
    var baseCol;
    if (br.hard) baseCol = br.cracked ? '#8a3f3c' : '#F0736F';
    else {
      var t = i / BK.bricks.length;
      baseCol = 'hsl(' + Math.round(190 - t * 40) + ',55%,' + (br.cracked ? 30 : 48) + '%)';
    }
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(br.x, br.y, br.w, br.h, 3);
    else ctx.rect(br.x, br.y, br.w, br.h);
    ctx.fillStyle = baseCol; ctx.fill();
    // 顶高光：一条半透明白，让砖有立体边
    ctx.fillStyle = 'rgba(255,255,255,.16)';
    ctx.fillRect(br.x + 2, br.y + 1.5, br.w - 4, 1.5);
    if (br.hard) {
      ctx.strokeStyle = 'rgba(0,0,0,.35)'; ctx.lineWidth = 1;
      ctx.stroke();
    }
  }
  // 挡板：琥珀辉光
  var p = BK.paddle;
  ctx.save();
  ctx.shadowColor = 'rgba(242,181,68,.55)'; ctx.shadowBlur = 16;
  ctx.fillStyle = '#F2B544';
  ctx.beginPath();
  if (ctx.roundRect) ctx.roundRect(p.x - p.w / 2, p.y, p.w, p.h, 3);
  else ctx.rect(p.x - p.w / 2, p.y, p.w, p.h);
  ctx.fill(); ctx.restore();
  // 球：辉光 + 短拖尾（沿速度反方向），让运动看得见
  var b = BK.ball;
  if (!b.stuck && (b.vx || b.vy)) {
    var sp = Math.sqrt(b.vx*b.vx + b.vy*b.vy) || 1;
    ctx.beginPath();
    ctx.moveTo(b.x, b.y);
    ctx.lineTo(b.x - b.vx/sp * b.r * 3.2, b.y - b.vy/sp * b.r * 3.2);
    ctx.strokeStyle = 'rgba(230,236,245,.28)'; ctx.lineWidth = b.r * 1.1;
    ctx.lineCap = 'round'; ctx.stroke();
  }
  ctx.save();
  ctx.shadowColor = 'rgba(230,236,245,.7)'; ctx.shadowBlur = 14;
  ctx.beginPath();
  ctx.arc(b.x, b.y, b.r, 0, Math.PI * 2);
  ctx.fillStyle = '#F4F8FF'; ctx.fill(); ctx.restore();
  // 贴球提示
  if (b.stuck && !BK.done) {
    ctx.fillStyle = 'rgba(230,236,245,.75)';
    ctx.font = '13px system-ui';
    ctx.fillText('点击 / 空格 发球', W / 2 - 52, H - 60);
  }
  if (BK.paused) {
    ctx.fillStyle = 'rgba(0,0,0,.55)'; ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = '#E6ECF5'; ctx.font = '24px system-ui';
    ctx.fillText('已暂停（P 继续）', W / 2 - 80, H / 2);
  }
}

/* ── 入口（boot.js showView 调） ──────────────────────────────── */
function bkStop() {
  BK.running = false; BK.done = true; BK.tok = null;
  cancelAnimationFrame(BK.raf);
  clearInterval(BK.siv);
  window.removeEventListener('keydown', bkKey);
  window.removeEventListener('keyup', bkKeyUp);
}

function renderBreakout() {
  var p = $('breakoutPanel');
  if (!p) return;
  bkStop();
  p.innerHTML = '<div id="breakoutStatus" class="composer-status"></div>'
    + '<div id="breakoutGame"><div class="hint" style="display:block;margin:20px 0">加载中…</div></div>';
  bkRenderShell();
  bkBindStage();
}

export { BK, bkStop, renderBreakout };
