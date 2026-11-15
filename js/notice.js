/* notice.js — 官方公告 / bug 汇报（2026-11-07 用户拍板）
 * 不新建数据模型：公告和 bug 本身就是一条带 kind 的 message，
 * 评论复用 /api/comment、表态复用 /api/message/like，管理员白名单在 data/admins.json。
 * 真·选项投票按拍板不做，用已有的 👍 表态；发公告入口只对 amIAdmin 显示。
 * hbLoop 每 10 秒会喂一次 /api/state，所以这里按数据签名跳过无变化重建，
 * 避免把用户正在输入的评论框刷掉。
 */
import { $, esc } from './core.js';
import { confirmAction, toastErr, toastInfo, toastOk } from './ui.js';
import { apiPost } from './http.js';
import { S } from './store.js';

/* 上次渲染的数据签名（公告数组 + 是否管理员）；相同就跳过重建，
 * 避免 10 秒心跳把用户正在输入的评论框 / 公告框刷掉。 */
var _sig = '';

/* 匿名时给空串而不是 undefined：请求照发，由服务端按匿名处理
 * （点赞会被 403，纯文字评论匿名仍可发）。登录提示只放在 doLike 里。 */
function cred() {
  return (S.PASS && S.PASS.id) ? { pass: S.PASS.id, sig: S.PASS.sig } : { pass: '', sig: '' };
}

/* 先浅拷贝 body 再注入 pass/sig，不污染调用方对象；body 必须是普通对象。
 * 返回 r.json() 的 promise，网络失败不吞——调用方统一用空 .catch 兜住。 */
function post(url, body) {
  var c = cred(), payload = {};
  Object.keys(body).forEach(function (k) { payload[k] = body[k]; });
  payload.pass = c.pass; payload.sig = c.sig;
  return apiPost(url, payload).then(function (r) { return r.json(); });
}

/* 只取 /api/state 里的 notices / amIAdmin（同一接口也被 10 秒心跳复用）；
 * 带 pass/sig 才可能拿到 amIAdmin。失败静默，等下一拍心跳自然重试。 */
function pull() {
  var c = cred();
  var q = c.pass ? ('?pass=' + encodeURIComponent(c.pass) + '&sig=' + encodeURIComponent(c.sig)) : '';
  return fetch('/api/state' + q).then(function (r) { return r.json(); })
    .then(function (d) { renderNotices(d.notices, d.amIAdmin); }).catch(function () {});
}

/* 点赞是 toggle（服务端按 pid 增删 likes），这里不本地改数字，
 * 成功后 pull 拿权威计数；匿名先在前端挡下，省一次必然 403。 */
function doLike(mid) {
  if (!cred().pass) { toastErr('登录通行证才能点赞'); return; }
  post('/api/message/like', { id: mid }).then(function (d) {
    if (d.error) { toastErr(d.error); return; }
    pull();
  }).catch(function () {});
}

/* 评论上限 140 与服务端 MAX_COMMENT 对齐（input 的 maxlength 只是第一道）。
 * 成功后 pull 会整块重建，输入框随之清空（内容已提交），别当丢稿。 */
function doComment(card) {
  var inp = card.querySelector('.nt-input');
  var txt = inp ? inp.value.trim() : '';
  if (!txt) { toastInfo('先写点什么再发'); return; }
  post('/api/comment', { id: card.getAttribute('data-nt'), text: txt }).then(function (d) {
    if (d.error) { toastErr(d.error); return; }
    toastOk('回好了 ✓');
    pull();
  }).catch(function () {});
}

/* 删除权限前端只决定「按钮显不显示」，真正校验在服务端：作者本人或管理员白名单。 */
/* 2026-11-15：原生 confirm 换成站内 shared Dialog（DESIGN §7）——
   写清删的是公告还是 bug、评论会一起没、不可恢复；危险键红、默认焦点在取消。 */
function doDel(mid, isBug) {
  return confirmAction({
    title: isBug ? '删除这条 bug 反馈？' : '删除这条公告？',
    body: isBug ? '这条反馈和它下面的回复会一起删掉，删了不能恢复。'
                : '这条公告和它下面的评论会一起删掉，删了不能恢复。',
    okText: '永久删除', danger: true, failText: '没删掉，稍后再试',
    onConfirm: function () {
      return post('/api/message/del', { id: mid }).then(function (d) {
        if (d.error) throw new Error(d.error);
        pull();
      });
    }
  }).then(function (ok) { if (ok) toastOk('已删除'); });
}

/* kind 只有 'notice' | 'bug'；服务端只允许管理员发 notice（前端按钮也只在 amIAdmin 时出现）。
 * 公告上限 1000 字与服务端 MAX_MESSAGE 对齐；成功后清空 textarea。 */
function doNew(kind) {
  var el = $('ntText'), txt = el ? el.value.trim() : '';
  if (!txt) { toastInfo('先写点内容'); return; }
  post('/api/message', { text: txt, kind: kind }).then(function (d) {
    if (d.error) { toastErr(d.error); return; }
    el.value = '';
    toastOk(kind === 'notice' ? '公告已发布 ✓' : '已记下，谢谢反馈 ✓');
    pull();
  }).catch(function () {});
}

/* 入口：list / amIAdmin 来自 /api/state 的 notices / amIAdmin。
 * 每条字段 {id, kind('notice'|'bug'), text, name, pid, likes[pid], comments[{id,name,text}],
 * bug_status('fixed' = 已修)}；name 是服务端按 pid 现解析的显示名。
 * 除静态标签外所有文本都过 esc（含 data-nt 属性值），加新字段时照做。 */
export function renderNotices(list, amIAdmin) {
  var box = $('noticeStrip');
  if (!box) return;
  var items = list || [];
  var sig = JSON.stringify([items, !!amIAdmin]);
  if (sig === _sig && box.innerHTML) return;      // 数据没变别重建，保住正在输入的框
  _sig = sig;

  var head = '<div class="feed-head"><span class="tag">公告 / 反馈</span>'
    + '<span class="hint">' + (items.length ? items.length + ' 条' : '还没有公告') + '</span></div>';
  /* 删除按钮只给管理员或这条 bug 的作者本人；服务端还会再复核一次权限。 */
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

  /* 每次重建整体替换 onclick / onkeydown（不是 addEventListener），反复渲染不会叠监听；
   * 动作按 data-nt-* 委托到最近的 [data-nt] 卡片。 */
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
  /* 评论 input 里 Enter = 发送；公告 textarea 的 Enter 留给换行（发送只走按钮）。 */
  box.onkeydown = function (e) {
    if (e.key !== 'Enter') return;
    if (e.target.classList.contains('nt-input')) { doComment(e.target.closest('[data-nt]')); return; }
    // ntText 是 textarea：Enter=换行（多行公告刚需），发送走按钮
  };
}
