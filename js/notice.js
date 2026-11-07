/* notice.js — 官方公告 / bug 汇报（2026-11-07 用户拍板）
 * 不新建数据模型：公告和 bug 本身就是一条带 kind 的 message，
 * 评论复用 /api/comment、表态复用 /api/message/like，管理员白名单在 data/admins.json。
 * 真·选项投票按拍板不做，用已有的 👍 表态；发公告入口只对 amIAdmin 显示。
 * hbLoop 每 10 秒会喂一次 /api/state，所以这里按数据签名跳过无变化重建，
 * 避免把用户正在输入的评论框刷掉。
 */
import { $, esc, toast } from './core.js';
import { apiPost } from './http.js';
import { S } from './store.js';

var _sig = '';

function cred() {
  return (S.PASS && S.PASS.id) ? { pass: S.PASS.id, sig: S.PASS.sig } : { pass: '', sig: '' };
}

function post(url, body) {
  var c = cred(), payload = {};
  Object.keys(body).forEach(function (k) { payload[k] = body[k]; });
  payload.pass = c.pass; payload.sig = c.sig;
  return apiPost(url, payload).then(function (r) { return r.json(); });
}

function pull() {
  var c = cred();
  var q = c.pass ? ('?pass=' + encodeURIComponent(c.pass) + '&sig=' + encodeURIComponent(c.sig)) : '';
  return fetch('/api/state' + q).then(function (r) { return r.json(); })
    .then(function (d) { renderNotices(d.notices, d.amIAdmin); }).catch(function () {});
}

function doLike(mid) {
  if (!cred().pass) { toast('登录通行证才能点赞'); return; }
  post('/api/message/like', { id: mid }).then(function (d) {
    if (d.error) { toast('<span class="err">' + esc(d.error) + '</span>'); return; }
    pull();
  }).catch(function () {});
}

function doComment(card) {
  var inp = card.querySelector('.nt-input');
  var txt = inp ? inp.value.trim() : '';
  if (!txt) { toast('先写点什么再发'); return; }
  post('/api/comment', { id: card.getAttribute('data-nt'), text: txt }).then(function (d) {
    if (d.error) { toast('<span class="err">' + esc(d.error) + '</span>'); return; }
    toast('回好了 ✓');
    pull();
  }).catch(function () {});
}

function doDel(mid, isBug) {
  if (!window.confirm(isBug ? '删掉这条 bug 反馈？' : '删掉这条公告？（评论一并删，不可恢复）')) return;
  post('/api/message/del', { id: mid }).then(function (d) {
    if (d.error) { toast('<span class="err">' + esc(d.error) + '</span>'); return; }
    toast('已删除');
    pull();
  }).catch(function () {});
}

function doNew(kind) {
  var el = $('ntText'), txt = el ? el.value.trim() : '';
  if (!txt) { toast('先写点内容'); return; }
  post('/api/message', { text: txt, kind: kind }).then(function (d) {
    if (d.error) { toast('<span class="err">' + esc(d.error) + '</span>'); return; }
    el.value = '';
    toast(kind === 'notice' ? '公告已发布 ✓' : '已记下，谢谢反馈 ✓');
    pull();
  }).catch(function () {});
}

export function renderNotices(list, amIAdmin) {
  var box = $('noticeStrip');
  if (!box) return;
  var items = list || [];
  var sig = JSON.stringify([items, !!amIAdmin]);
  if (sig === _sig && box.innerHTML) return;      // 数据没变别重建，保住正在输入的框
  _sig = sig;

  var head = '<div class="feed-head"><span class="tag">公告 / 反馈</span>'
    + '<span class="hint">' + (items.length ? items.length + ' 条' : '还没有公告') + '</span></div>';
  var body = items.map(function (m) {
    var isBug = m.kind === 'bug';
    var tag = isBug
      ? '<span class="nt-tag bug">🐞 bug 汇报 · ' + (m.bug_status === 'fixed' ? '已修' : '待处理') + '</span>'
      : '<span class="nt-tag official">✦ 官方公告</span>';
    var cs = m.comments || [], likes = (m.likes || []).length;
    var mine = cred().pass && (m.likes || []).indexOf(cred().pass) >= 0;
    return '<div class="nt-card ' + (isBug ? 'bug' : 'official') + '" data-nt="' + esc(m.id) + '">'
      + '<div class="nt-top">' + tag + '<span class="nt-by">' + esc(m.name || '群友') + '</span></div>'
      + '<div class="nt-text">' + esc(m.text || '') + '</div>'
      + '<div class="nt-acts">'
      + '<button class="nt-like' + (mine ? ' on' : '') + '" type="button" data-nt-like="1">👍 ' + likes + '</button>'
      + '<button class="nt-cmt" type="button" data-nt-cmt="1">评论 ' + cs.length + ' →</button>'
      + ((amIAdmin || (isBug && m.pid && m.pid === cred().pass))
          ? '<button class="nt-del" type="button" data-nt-del="1">删除</button>' : '')
      + '</div>'
      + '<div class="nt-thread" hidden>'
      + cs.map(function (c) {
          return '<div class="nt-c"><b>' + esc(c.name || '群友') + '</b> ' + esc(c.text || '') + '</div>';
        }).join('')
      + '<div class="nt-form"><input class="nt-input" maxlength="140" placeholder="说点什么…">'
      + '<button class="btn small" type="button" data-nt-send="1">发送</button></div>'
      + '</div></div>';
  }).join('');
  // 长公告 + 换行（用户实测反馈）：单行 input 换 textarea，上限对齐服务端 MAX_MESSAGE=1000。
  // Enter 在 textarea 里是换行不是发送——发送只走按钮（doNew），onkeydown 不再拦 ntText。
  var compose = '<div class="nt-compose">'
    + '<textarea id="ntText" maxlength="1000" rows="' + (amIAdmin ? 3 : 2) + '" placeholder="'
    + (amIAdmin ? '写一条官方公告（可换行，1000 字内），点「发公告」送达' : '发现了啥问题？在这儿说一声（可换行）')
    + '"></textarea>'
    + (amIAdmin ? '<button class="btn small primary" type="button" data-nt-new="notice">发公告</button>' : '')
    + '<button class="btn small" type="button" data-nt-new="bug">汇报 bug</button></div>';
  box.innerHTML = head + body + compose;

  box.onclick = function (e) {
    var t = e.target;
    var like = t.closest('[data-nt-like]');
    if (like) { doLike(like.closest('[data-nt]').getAttribute('data-nt')); return; }
    var cmt = t.closest('[data-nt-cmt]');
    if (cmt) {
      var th = cmt.closest('[data-nt]').querySelector('.nt-thread');
      th.hidden = !th.hidden;
      if (!th.hidden) { var i = th.querySelector('.nt-input'); if (i) i.focus(); }
      return;
    }
    var send = t.closest('[data-nt-send]');
    if (send) { doComment(send.closest('[data-nt]')); return; }
    var nw = t.closest('[data-nt-new]');
    if (nw) { doNew(nw.getAttribute('data-nt-new')); return; }
    var del = t.closest('[data-nt-del]');
    if (del) {
      var card = del.closest('[data-nt]');
      doDel(card.getAttribute('data-nt'), card.classList.contains('bug'));
      return;
    }
  };
  box.onkeydown = function (e) {
    if (e.key !== 'Enter') return;
    if (e.target.classList.contains('nt-input')) { doComment(e.target.closest('[data-nt]')); return; }
    // ntText 是 textarea：Enter=换行（多行公告刚需），发送走按钮
  };
}
