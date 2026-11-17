/* achfx.js — 成就解锁揭幕（2026-11-07）
 * 背景：check_ach() 会返回新解锁列表，但各游戏结算调用点都丢弃了返回值，
 * 回包里没有「解锁事件」。这里不碰后端协议，改用 /api/pass/profile 的全量 ach
 * 与 localStorage 的「已见过集合」做差，差出来的就是本次新解锁。
 * - 首次访问只建基线不庆祝，老玩家进站不会被历史成就刷屏
 * - 铭牌（稀有役）走揭幕大卡；普通成就只走右下角小卡，不遮屏
 * - 每个通行证独立 seen；一次最多连播 6 张；点遮罩 / Esc / 5.2s 自动收
 * - prefers-reduced-motion:reduce 退化为静态卡，无动画
 * - ?achfx=国士无双 可预览动效（不写 seen、不产生真实解锁）
 */
import { esc } from './core.js';
import { nameInText } from './room.js';
import { toastHtml } from './ui.js';

/* 铭牌（稀有成就）id：与 gq/points.py 的 NAMEPLATE_IDS、js/boot.js 的 NP_ACH
 * 三处逐个对应（共 16 个），改一处必须同步另两处——这里决定走「揭幕大卡」还是
 * 「右下角小卡」。 */
var NP = ['mj_chinitsu','mj_kokushi','mj_kokushi13','mj_chuuren','mj_chinroto','mj_ryuisou',
  'mj_tsuisou','mj_daisangen','mj_suuankou','mj_suuankou_tanki','mj_tenhou','mj_chiihou',
  'gkai_d5_white','rg_hand1e14','rg_hand1e20','rg_hand1e24'];
/* 铭牌档位（2026-11-17）：铜/银/金/彩虹；服务端 ach[].tier 下发，缺省按金处理。 */
var TIER_TXT = {bronze:'铜', silver:'银', gold:'金', rainbow:'彩虹'};
function tierOf(a){ var t=(a&&a.tier)||'gold'; return TIER_TXT[t]?t:'gold'; }
/* 铭牌炫耀文案按 id 识别游戏（原来写死「璃魂麻将稀有役」，肉鸽/五子棋铭牌会说错） */
function plaqueGame(id){
  id = String(id || '');
  if (id.indexOf('rg_') === 0) return '肉鸽牌局';
  if (id.indexOf('gkai_') === 0) return '五子棋';
  return '璃魂麻将';
}
/* seen 的存储键前缀；数据形状变了就升 v2，否则旧数据会被当新格式误读 */
var KEY = 'gq-ach-seen-v1';
var queue = [], busy = false, mask = null;

/* 按通行证分桶（`gq-ach-seen-v1:<id>`）；读 gq-pass 失败或匿名时用公共桶。
 * seen 只是客户端的「已播过」去重，清 localStorage 会重播历史成就——可接受。 */
function keyOf(){
  var id = '';
  try { var p = JSON.parse(localStorage.getItem('gq-pass') || 'null'); id = (p && p.id) || ''; } catch (e) {}
  return KEY + (id ? ':' + id : '');
}
/* 读不到或解析失败返回 null = 首次访问，交给 syncAch 建基线；写入失败静默（隐私模式） */
function readSeen(){
  try { var s = JSON.parse(localStorage.getItem(keyOf()) || 'null'); return Array.isArray(s) ? s : null; }
  catch (e) { return null; }
}
function writeSeen(ids){
  try { localStorage.setItem(keyOf(), JSON.stringify(ids)); } catch (e) {}
}
/* 系统级「减少动态效果」偏好；matchMedia 缺失时当 false（照常播动画） */
function reduce(){
  return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
}
function isNp(a){ return NP.indexOf(a.id) >= 0; }

/* 入参是 /api/pass/profile 的 ach：[{id, name, desc, unlocked}]，只认 unlocked 的。
 * 首次（seen 为 null）只建基线不庆祝，老玩家进站不会被历史成就刷屏。
 * seen 写回「当前全部已解锁」顺带裁掉失效 id；新解锁铭牌优先排，最多连播 6 张。 */
export function syncAch(achs){
  if (!Array.isArray(achs) || !achs.length) return;
  var on = achs.filter(function (a) { return a && a.unlocked && a.id; })
               .map(function (a) { return a.id; });
  var seen = readSeen();
  if (seen === null) { writeSeen(on); return; }        // 首次：建基线，不庆祝
  var map = {}; seen.forEach(function (id) { map[id] = 1; });
  var fresh = achs.filter(function (a) { return a && a.unlocked && a.id && !map[a.id]; });
  writeSeen(on);
  if (!fresh.length) return;
  fresh.sort(function (a, b) { return (isNp(b) ? 1 : 0) - (isNp(a) ? 1 : 0); });
  queue = queue.concat(fresh.slice(0, 6));  // 一次最多连播 6 张，补发成就时不刷屏
  if (!busy) next();
}

/* 串行播放：一次只处理一张。铭牌走大卡（等人收起），普通成就走 toast 停 850ms；
 * 队列空了才把 busy 置回 false，下一次 syncAch 才能重新启动。 */
function next(){
  if (!queue.length) { busy = false; return; }
  busy = true;
  var a = queue.shift();
  if (isNp(a)) unveil(a, next);
  else {
    toastHtml('<span class="achfx-mini">✦ 解锁成就 <b>「' + esc(a.name) + '」</b></span>', { type: 'points' });
    setTimeout(next, 850);
  }
}

/* 同屏只允许一个揭幕：mask 还在就直接 done()，不叠层（预览态也会占住它）。
 * o 里的文本一律当**纯文本**处理：这里统一 esc，调用方别自己转义（会把 &amp; 二次转义）。
 * 自动收：常规 5.2s、减少动效时 6.5s；点遮罩空白 / Esc / 「收下」都会提前结束。 */
function showCard(o, done){
  if (mask) return done();                 // 已有揭幕在播（例如预览态），不叠层
  var m = document.createElement('div');
  m.className = 'achfx-mask';
  m.setAttribute('role', 'dialog');
  m.setAttribute('aria-modal', 'true');
  m.setAttribute('aria-label', o.label || '揭幕');
  m.innerHTML = '<div class="achfx-card' + (o.cardClass ? ' ' + esc(o.cardClass) : '') + '">'
    + '<div class="achfx-kicker">' + esc(o.kicker || '') + '</div>'
    + '<div class="achfx-seal" aria-hidden="true">' + esc(o.seal || '✦') + '</div>'
    + '<div class="achfx-name' + (o.nameClass ? ' ' + esc(o.nameClass) : '') + '">' + esc(o.name || '') + '</div>'
    + '<div class="achfx-desc">' + esc(o.desc || '') + '</div>'
    + '<div class="achfx-rule">' + esc(o.rule || '') + '</div>'
    + '<div class="achfx-acts">'
    + '<button class="btn small primary" type="button" data-achfx="copy">复制炫耀文案</button>'
    + '<button class="btn small" type="button" data-achfx="close">收下 ✓</button>'
    + '</div></div>';
  document.body.appendChild(m);
  mask = m;

  var copyBtn = m.querySelector('[data-achfx="copy"]');
  copyBtn.onclick = function (e) {
    e.stopPropagation();
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(o.copyText || '').then(function () { copyBtn.textContent = '已复制 ✓'; },
        function () { copyBtn.textContent = '复制失败，手动截个图吧'; });
    } else copyBtn.textContent = '复制失败，手动截个图吧';
  };
  var closeBtn = m.querySelector('[data-achfx="close"]');
  closeBtn.onclick = function (e) { e.stopPropagation(); finish(); };
  m.onclick = function (e) { if (e.target === m) finish(); };  // 只点遮罩空白处跳过，点卡片不误关
  try { copyBtn.focus(); } catch (e) {}   // 焦点落在主操作，Enter 直接复制、Esc 仍可关
  function onKey(e) { if (e.key === 'Escape') finish(); }
  document.addEventListener('keydown', onKey);
  var timer = setTimeout(finish, reduce() ? 6500 : 5200);

  /* 收起幂等：先确认 mask 还在，防止点击与定时器同时触发、把队列多推一拍 */
  function finish() {
    if (!mask) return;                     // 防重复收起导致队列重复推进
    clearTimeout(timer);
    document.removeEventListener('keydown', onKey);
    var el = mask; mask = null;
    el.classList.add('out');
    setTimeout(function () { el.remove(); done(); }, reduce() ? 0 : 300);
  }
}

/* 铭牌（稀有成就）揭幕：走 showCard 的通用壳，文案是铭牌专属的那一套 */
function unveil(a, done){
  var t = tierOf(a);
  showCard({
    cardClass: 'achfx-tier-' + t,
    kicker: '铭牌 · ' + TIER_TXT[t] + '级成就',
    seal: t === 'rainbow' ? '✺' : '✦',
    name: a.name,
    desc: a.desc || '',
    rule: '已收入铭牌册 · 去个人资料戴上，牌桌和留言里都会亮铭牌',
    label: '解锁铭牌「' + a.name + '」',
    copyText: '【群内战绩】我拿下了' + TIER_TXT[t] + '级铭牌「' + a.name + '」· '
      + plaqueGame(a.id) + ' ' + (t === 'rainbow' ? '✺' : '✦')
  }, done);
}

/* ---------- 荣誉标识揭幕（2026-11-15） ----------
 * 荣誉只能后台授予（ops.py honor），服务端每次 boot 都下发自己的 honor 对象。
 * 这里沿用成就那套「全量下发 + 本地 seen 签名做差」，差出来就播一张揭幕大卡：
 * - 只有本人 boot 时会调用，所以别人的荣誉不会在你屏幕上弹（不刷屏）
 * - 首次见到（本地没记录）就弹：荣誉是全新的东西，不存在历史成就刷屏的问题
 * - 换色 / 换称号 / 加符号（签名变了）再弹一次；签名一样就不弹
 * - 管理员收走荣誉（honor 变空）只清记录，不弹「被摘掉」——没必要给人添堵
 * - 弱网/隐私模式读不到 localStorage：宁可不弹，也不每次刷新都弹
 */
var HKEY = 'gq-honor-seen-v1';
var HCOLOR = { amber: '琥珀金', violet: '紫罗兰', mint: '薄荷绿', sky: '天空蓝', rose: '玫红',
               bronze: '铜', silver: '银', gold: '金', rainbow: '彩虹' };

export function syncHonor(pass, honor){
  /* 铭牌派生的名字装饰（src=nameplate）不是「站主授予」，不弹荣誉揭幕。 */
  if (honor && honor.src === 'nameplate') return;
  var pid = (pass && pass.id) || '';
  var key = HKEY + (pid ? ':' + pid : '');
  var c = (honor && honor.c) || '', pre = (honor && honor.pre) || '';
  var post = (honor && honor.post) || '', title = (honor && honor.t) || '';
  var sig = c || pre || post || title ? [c, pre, post, title].join('|') : '';
  var seen = null;
  try { seen = localStorage.getItem(key); } catch (e) { return; }   // 读不到就不弹
  if (!sig) { try { localStorage.removeItem(key); } catch (e) {} return; }
  if (seen === sig) return;                                          // 没变化
  try { localStorage.setItem(key, sig); } catch (e) {}
  var sym = pre + post;
  var bits = [];
  if (c) bits.push(HCOLOR[c] || c);
  if (sym) bits.push('符号 ' + sym);
  var name = title || (pass && pass.name) || '荣誉标识';
  showCard({
    kicker: '荣誉标识 · 站主授予',
    seal: pre || post || '✦',
    name: name,
    nameClass: c ? 'nmc-' + c : '',
    desc: (bits.length ? '名字显示为' + bits.join(' + ') + '，' : '') + '座位、留言、榜单和档案里都能看到。',
    rule: '手工授予的测试荣誉 · 不占成就与铭牌槽，只影响展示',
    label: '荣誉标识「' + name + '」',
    copyText: '【群内荣誉】我在群里的名字挂上了「' + name + '」' + sym
  }, function () {});
}

/* ---------- 全站金色播报条 ----------
 * 数据来自 /api/reports 里带 pin 的铭牌播报（后端按 ts 倒序、只给最近 3 条）。
 * 飘条挂在 body 上并 fixed 定位，切到任何视图都还在；关过的一条按 ts+txt 记住，
 * 直到出现更新的播报才再弹，避免 7 天里天天被同一条糊脸。
 */
function hideTicker(){
  var el = document.getElementById('achTicker');
  if (el) el.remove();
  document.body.classList.remove('has-ach-ticker');
}
/* reps 是 /api/reports 的 reports 数组（后端按 ts 倒序，pin 的最多 3 条）。
 * 只取第一条 pin；stamp = `ts|txt`，用户关掉后写 localStorage，直到出现更新的播报才再弹。
 * top.txt 已 esc；days 是后端算好的剩余天数，缺省 7；onGo 非函数就忽略。 */
export function renderTicker(reps, onGo){
  var pin = (reps || []).filter(function (r) { return r && r.pin; });
  if (!pin.length) { hideTicker(); return; }
  var top = pin[0];
  var stamp = String(top.ts || '') + '|' + String(top.txt || '');
  var seen = '';
  try { seen = localStorage.getItem('gq-ach-ticker-seen') || ''; } catch (e) {}
  if (seen === stamp) { hideTicker(); return; }
  var el = document.getElementById('achTicker');
  if (el && el.getAttribute('data-stamp') === stamp) return;   // 同一条别反复重建
  if (!el) {
    el = document.createElement('div');
    el.id = 'achTicker';
    el.className = 'ach-ticker';
    el.setAttribute('role', 'status');
    document.body.appendChild(el);
  }
  el.setAttribute('data-stamp', stamp);
  el.innerHTML = '<span class="ach-ticker-mark" aria-hidden="true">✦</span>'
    + '<span class="ach-ticker-txt"><b>铭牌解锁 · 全站播报</b><span>' + nameInText(top.txt, top.nm, top.h) + '</span></span>'
    + '<span class="ach-ticker-days">置顶剩 ' + (Number(top.days) || 7) + ' 天</span>'
    + '<button class="ach-ticker-go" type="button">看战报 →</button>'
    + '<button class="ach-ticker-x" type="button" aria-label="收起这条播报">×</button>';
  document.body.classList.add('has-ach-ticker');
  el.querySelector('.ach-ticker-x').onclick = function () {
    try { localStorage.setItem('gq-ach-ticker-seen', stamp); } catch (e) {}
    hideTicker();
  };
  el.querySelector('.ach-ticker-go').onclick = function () {
    if (typeof onGo === 'function') onGo();
  };
}

/* 预览入口：只给验收用，不写 seen、不产生真实解锁 */
try {
  var _q = new URLSearchParams(location.search);
  var q = _q.get('achfx');
  if (q) setTimeout(function () {
    unveil({ id: 'preview', name: q, desc: '铭牌 · 稀有成就（动效预览）',
             tier: _q.get('achtier') || 'gold' }, function () {});
  }, 700);
  var tq = _q.get('achticker');
  if (tq) setTimeout(function () {
    renderTicker([{ pin: 1, ts: 'preview', days: 7,
      txt: '琉小凜 解锁铭牌「' + tq + '」' }], function () {});
  }, 500);
} catch (e) {}
