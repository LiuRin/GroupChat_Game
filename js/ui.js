/* ui.js — 全站共享反馈层：Toast / Dialog / 行内错误（2026-11-15，按 docs/DESIGN.md §6 §7）
 *
 * 为什么单独一个文件：DESIGN §12 要求「全站反馈组件走共享实现，不在每个游戏复制
 * 一份 Toast/Dialog」。core.js 是叶子工具层（$ / esc / tpl），反馈组件有自己的
 * DOM 生命周期与焦点管理，所以另立 ui.js，由 core.js 反向引用（toast 家族保留旧签名，
 * 调用方零改动）。core.js ↔ ui.js 是一处有意的循环依赖：两边都只在函数体内用对方，
 * 模块求值期不调用，ESM 的函数声明提升保证安全。
 *
 * 硬规则（DESIGN 摘要）：
 * - Toast 是非阻塞简报：不承载必须处理的错误、不放多个按钮、不代替页面状态。
 * - 同类连续事件合并去重；同时最多 3 条；3.4s 左右自动消失。
 * - 用户/服务端文本走 toastMsg/confirmAction 的纯文本入口自动 esc；旧的 toast(html)
 *   只收调用方已经 esc 过的静态片段（保留兼容，别在新代码里用）。
 * - Dialog 只用于「不可逆后果 / 集中短任务 / 详情」；确认文案必须写清对象、后果、
 *   按钮动作；危险操作默认焦点在安全按钮，且悬停不得变琥珀。
 * - 不伪造撤销：后端没有恢复能力的操作不出现「撤销」。
 */

import { esc, fmt } from './core.js';

/* ============================ 一、Toast ============================ */

var MAX_TOASTS = 3;
/* 停留时长：错误要够读完一句「发生了什么 + 能做什么」；带操作的提示会更久（未来扩展） */
var LIFE = { info: 3400, success: 3400, points: 3600, error: 4600 };
var ICON = { info: 'i', success: '✓', points: '✦', error: '!' };

/* 容器懒创建：首次弹才挂到 body，非阻塞（pointer-events:none），
 * role=status + aria-live=polite 让读屏在播报间隙读，不打断当前操作。 */
function toastWrap() {
  var w = document.getElementById('toastWrap');
  if (!w) {
    w = document.createElement('div');
    w.id = 'toastWrap';
    w.className = 'toast-wrap ui-toasts';
    w.setAttribute('role', 'status');
    w.setAttribute('aria-live', 'polite');
    w.setAttribute('aria-relevant', 'additions');
    document.body.appendChild(w);
  }
  return w;
}

/* 去重键：类型 + 去标签后的文本。同一个「+8 分」连弹两次要合并成一条 ×2，
 * 而不是叠两条让人以为发了两次奖励。 */
function toastKey(type, text) {
  return type + '|' + String(text == null ? '' : text)
    .replace(/<[^>]*>/g, '').replace(/\s+/g, ' ').trim();
}

function removeToast(el, instant) {
  if (!el || !el.parentNode) return;
  if (el._uiTimer) { clearTimeout(el._uiTimer); el._uiTimer = null; }
  if (instant || !animOn()) { el.parentNode.removeChild(el); return; }
  el.classList.add('ui-toast-out');
  setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 220);
}

/* 归并：同键的旧 toast 直接复用节点 + 计数，避免「轮询每轮弹一条」。 */
function mergeToast(wrap, key) {
  var list = wrap.querySelectorAll('.ui-toast');
  for (var i = 0; i < list.length; i++) {
    if (list[i].getAttribute('data-ui-key') === key) return list[i];
  }
  return null;
}

function bumpCount(el) {
  var n = parseInt(el.getAttribute('data-ui-count') || '1', 10) + 1;
  el.setAttribute('data-ui-count', String(n));
  var badge = el.querySelector('.ui-toast-n');
  if (!badge) {
    badge = document.createElement('span');
    badge.className = 'ui-toast-n';
    badge.setAttribute('aria-hidden', 'true');
    el.appendChild(badge);
  }
  badge.textContent = '×' + n;
}

function animOn() {
  try { return !window.matchMedia('(prefers-reduced-motion: reduce)').matches; }
  catch (e) { return true; }
}

/* 内部统一入口：`html` 视为可信静态片段（新代码请走 toastMsg）。
 * opts: {type, life, key} —— key 允许调用方自己给合并口径（如按游戏名合并）。 */
export function toastHtml(html, opts) {
  opts = opts || {};
  var type = ICON[opts.type] ? opts.type : 'info';
  var wrap = toastWrap();
  var key = opts.key || toastKey(type, html);

  var el = mergeToast(wrap, key);
  if (el) {                       // 同类连续事件：复用节点、计数 +1、重新计时
    bumpCount(el);
    if (el._uiTimer) clearTimeout(el._uiTimer);
    el._uiTimer = setTimeout(function () { removeToast(el); }, opts.life || LIFE[type]);
    return el;
  }

  while (wrap.children.length >= MAX_TOASTS) removeToast(wrap.firstElementChild, true);

  el = document.createElement('div');
  el.className = 'ui-toast ui-toast-' + type;
  el.setAttribute('data-ui-key', key);
  el.setAttribute('data-ui-count', '1');
  el.innerHTML = '<span class="ui-toast-i" aria-hidden="true">' + esc(ICON[type]) + '</span>'
    + '<span class="ui-toast-t">' + html + '</span>';
  wrap.appendChild(el);
  el._uiTimer = setTimeout(function () { removeToast(el); }, opts.life || LIFE[type]);
  return el;
}

/* 新代码主入口：纯文本自动转义。`opts.label` 是粗体前缀（如游戏名），也会转义；
 * `opts.num` 是要高亮的数字（mono + 琥珀），拼成 `<b class="ui-toast-num">+8 分</b>`。 */
export function toastMsg(text, opts) {
  opts = opts || {};
  var body = (opts.label ? '<b>' + esc(opts.label) + '</b> ' : '') + esc(text);
  if (opts.num != null && opts.num !== '')
    body += ' <b class="ui-toast-num">' + esc(String(opts.num)) + '</b>';
  return toastHtml(body, opts);
}
export function toastOk(text, opts) { return toastMsg(text, Object.assign({ type: 'success' }, opts)); }
export function toastErr(text, opts) { return toastMsg(text, Object.assign({ type: 'error' }, opts)); }
export function toastInfo(text, opts) { return toastMsg(text, Object.assign({ type: 'info' }, opts)); }

/* 积分提示：数字必须真的到账才弹（调用方保证 n>0），0 不弹「+0 分」。
 * 2026-11-15：数字走 fmt（最多两位小数），避免 0.1+0.2 那种尾巴出现在提示里。 */
export function toastPoints(n, label, opts) {
  if (!n) return;
  return toastMsg('', Object.assign({ type: 'points', label: label, num: '+' + fmt(n) + ' 分' }, opts));
}

/* ============================ 二、Dialog ============================ */

var _dlg = null;   // 单例：不叠加多层弹窗（DESIGN §7.3）

function focusables(root) {
  var sel = 'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),'
    + 'textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';
  var all = root.querySelectorAll(sel), out = [];
  for (var i = 0; i < all.length; i++) {
    var el = all[i];
    if (el.offsetWidth || el.offsetHeight || el.getClientRects().length) out.push(el);
  }
  return out;
}

function lockScroll(on) {
  if (on) {
    /* 补偿滚动条宽度，避免锁滚时整页横向跳一下（CLS 观感） */
    var sw = window.innerWidth - document.documentElement.clientWidth;
    document.body.classList.add('ui-lock');
    if (sw > 0) document.body.style.paddingRight = sw + 'px';
  } else {
    document.body.classList.remove('ui-lock');
    document.body.style.paddingRight = '';
  }
}

/* 关闭：交还焦点给触发元素（它可能已经被重渲染删掉 → 退回 body，不抛错）。 */
function closeDialog(result) {
  if (!_dlg) return;
  var d = _dlg; _dlg = null;
  document.removeEventListener('keydown', d.onKey, true);
  lockScroll(false);
  if (d.el.parentNode) d.el.parentNode.removeChild(d.el);
  if (d.returnFocus && d.returnFocus.isConnected && typeof d.returnFocus.focus === 'function') {
    try { d.returnFocus.focus(); } catch (e) {}
  }
  d.resolve(result);
}

/* 低层弹窗。字段：
 *   title      必填，可访问标题
 *   body       正文（纯文本，自动 esc；允许换行）
 *   detail     正文下方的补充块（可选，纯文本）
 *   content    正文后的交互 DOM 节点（可选，提交时暂停交互）
 *   okText / cancelText / closeText / busyText
 *   danger     true = 危险操作用红色确认键，默认焦点在「取消」
 *   onConfirm  可选，返回 Promise：确认时先进入 busy（防重复提交），
 *              失败（throw / resolve false）就留在弹窗里显示行内错误，不关闭。
 * 返回 Promise<boolean>：true = 用户确认并成功执行，false = 取消。
 */
export function confirmAction(opts) {
  opts = opts || {};
  if (_dlg) closeDialog(false);       // 不叠加：先收起上一个
  return new Promise(function (resolve) {
    var danger = !!opts.danger;
    var returnFocus = document.activeElement;
    var el = document.createElement('div');
    el.className = 'ui-modal';
    el.innerHTML =
      '<div class="ui-modal-card" role="dialog" aria-modal="true" aria-labelledby="uiDlgTitle">'
      + '<button type="button" class="ui-modal-x" aria-label="关闭"' + (opts.closeText ? '' : '') + '>&times;</button>'
      + '<h2 class="ui-modal-title" id="uiDlgTitle"></h2>'
      + '<div class="ui-modal-body" id="uiDlgBody"></div>'
      + '<div class="ui-modal-err" role="alert" hidden></div>'
      + '<div class="ui-modal-actions">'
      + '<button type="button" class="btn ui-modal-cancel"></button>'
      + '<button type="button" class="btn ui-modal-ok"></button>'
      + '</div></div>';
    document.body.appendChild(el);

    var card = el.querySelector('.ui-modal-card');
    var titleEl = el.querySelector('.ui-modal-title');
    var bodyEl = el.querySelector('.ui-modal-body');
    var errEl = el.querySelector('.ui-modal-err');
    var btnX = el.querySelector('.ui-modal-x');
    var btnCancel = el.querySelector('.ui-modal-cancel');
    var btnOk = el.querySelector('.ui-modal-ok');

    titleEl.textContent = opts.title || '确认操作';
    bodyEl.textContent = opts.body || '';
    if (opts.detail) {
      var d = document.createElement('div');
      d.className = 'ui-modal-detail';
      d.textContent = opts.detail;
      bodyEl.appendChild(d);
    }
    if (!opts.body && !opts.detail) bodyEl.hidden = true;
    /* 有正文时让读屏读「标题 + 后果」；body 隐藏时不给 describedby，免指到空节点 */
    if (!bodyEl.hidden) card.setAttribute('aria-describedby', bodyEl.id);
    if (opts.content) bodyEl.after(opts.content);
    btnCancel.textContent = opts.cancelText || '取消';
    btnOk.textContent = opts.okText || '确认';
    /* 只追加语义类，别整体覆盖 className——否则 .ui-modal-ok 这个钩子会被洗掉 */
    btnOk.classList.add(danger ? 'danger' : 'primary');
    if (danger) btnOk.classList.add('solid');
    if (opts.showCancel === false) btnCancel.hidden = true;
    btnOk.setAttribute('data-ui-ok', '1');
    if (opts.okAriaLabel) btnOk.setAttribute('aria-label', opts.okAriaLabel);

    var busy = false;
    function setBusy(on) {
      busy = on;
      [[btnOk, true], [btnCancel, false], [btnX, false]].forEach(function (p) {
        p[0].disabled = on;
        if (on && p[1]) p[0].setAttribute('aria-busy', 'true');
        else p[0].removeAttribute('aria-busy');
      });
      if (opts.content) opts.content.inert = on;
      if (opts.busyText) btnOk.textContent = on ? opts.busyText : opts.okText;
      card.classList.toggle('ui-busy', on);
      el.classList.toggle('ui-busy', on);
    }
    function showErr(msg) {
      errEl.textContent = msg;
      errEl.hidden = false;
    }
    function confirm() {
      if (busy) return;
      errEl.hidden = true;
      if (typeof opts.onConfirm !== 'function') { closeDialog(true); return; }
      var ret;
      try { ret = opts.onConfirm(); } catch (e) { showErr(errText(e)); return; }
      if (!ret || typeof ret.then !== 'function') { closeDialog(ret === false ? false : true); return; }
      setBusy(true);
      ret.then(function (ok) {
        if (ok === false) { setBusy(false); showErr(opts.failText || '没成功，可以重试或关掉'); return; }
        closeDialog(true);
      }, function (e) {
        setBusy(false);
        showErr(errText(e));
      });
    }
    function errText(e) {
      if (e && e.message) return String(e.message);
      if (typeof e === 'string' && e) return e;
      return opts.failText || '没成功，可以重试或关掉';
    }

    btnX.onclick = function () { if (!busy) closeDialog(false); };
    btnCancel.onclick = function () { if (!busy) closeDialog(false); };
    btnOk.onclick = confirm;
    /* 点遮罩 = 取消；提交中不响应（避免状态不明） */
    el.addEventListener('mousedown', function (e) { if (e.target === el && !busy) closeDialog(false); });

    /* 焦点约束：Tab 在卡内循环，Shift+Tab 反向；Escape = 安全出口 */
    var onKey = function (e) {
      if (e.key === 'Escape') { e.preventDefault(); if (!busy) closeDialog(false); return; }
      if (e.key !== 'Tab') return;
      var f = focusables(card);
      if (!f.length) { e.preventDefault(); return; }
      var first = f[0], last = f[f.length - 1], cur = document.activeElement;
      if (e.shiftKey && (cur === first || !card.contains(cur))) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && (cur === last || !card.contains(cur))) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', onKey, true);

    _dlg = { el: el, resolve: resolve, returnFocus: returnFocus, onKey: onKey };
    lockScroll(true);

    /* 默认焦点：危险操作落在安全按钮（取消），普通确认落在确认键。
       danger + showCancel:false 时取消键是 hidden 的（focus() 静默无效），回退到确认键。 */
    setTimeout(function () {
      var safe = opts.content ? btnX : ((danger && opts.showCancel !== false) ? btnCancel : btnOk);
      try { safe.focus(); } catch (e) {}
      if (document.activeElement !== safe) { try { btnOk.focus(); } catch (e) {} }
    }, 0);
  });
}

/* 只有「知道了」的告知弹窗（替代 alert，目前站内还没有调用点，留给后续需要时用） */
export function alertAction(opts) {
  opts = opts || {};
  return confirmAction(Object.assign({}, opts, {
    cancelText: opts.cancelText || '关闭',
    okText: opts.okText || '知道了',
    showCancel: false,
  })).then(function () { return true; });
}

/* ============================ 三、行内反馈 ============================ */

/* 必须处理的错误不走会消失的 Toast：挂在相关操作旁边，直到解决或重试。
 * host 可以是元素或 id；返回挂上去的节点（调用方可用 removeInlineError 清掉）。
 * opts: {retry: fn, retryText, tone:'error'|'warn'} —— retry 存在时给一颗「重试」按钮。 */
export function inlineError(host, msg, opts) {
  opts = opts || {};
  var h = typeof host === 'string' ? document.getElementById(host) : host;
  if (!h) return null;
  var el = h.querySelector('.ui-inline-err');
  if (!el) {
    el = document.createElement('div');
    el.className = 'ui-inline-err';
    el.setAttribute('role', 'alert');
    h.appendChild(el);
  }
  el.className = 'ui-inline-err' + (opts.tone === 'warn' ? ' ui-inline-warn' : '');
  el.innerHTML = '<span class="ui-inline-txt"></span>';
  el.querySelector('.ui-inline-txt').textContent = msg == null ? '' : String(msg);
  if (typeof opts.retry === 'function') {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn small ui-inline-retry';
    b.textContent = opts.retryText || '重试';
    b.onclick = function () { removeInlineError(h); opts.retry(); };
    el.appendChild(b);
  }
  return el;
}

export function removeInlineError(host) {
  var h = typeof host === 'string' ? document.getElementById(host) : host;
  if (!h) return;
  var el = h.querySelector('.ui-inline-err');
  if (el && el.parentNode) el.parentNode.removeChild(el);
}

/* 请求中的按钮态：置 aria-busy + 禁用，防止双击发两次请求（DESIGN §4.2）。
 * 用法：setBusy(btn,true) … finally setBusy(btn,false)；不吞异常，调用方自己 catch。 */
export function setBusy(btn, on, label) {
  if (!btn) return;
  if (on) {
    if (!btn.getAttribute('data-ui-label')) btn.setAttribute('data-ui-label', btn.textContent);
    btn.disabled = true;
    btn.setAttribute('aria-busy', 'true');
    if (label) btn.textContent = label;
  } else {
    btn.disabled = false;
    btn.removeAttribute('aria-busy');
    var old = btn.getAttribute('data-ui-label');
    if (old != null) { btn.textContent = old; btn.removeAttribute('data-ui-label'); }
  }
}
