/* room.js — 前端拆分步 5：共享房壳（spy/draw/duel/ddz/mj/gomoku 六游戏共用）
 * 从 boot.js 逐字迁出（2026-11-06）：房间请求/状态条/邀请复制/局中暂离回桌（I-07）/大厅模板/
 * URL 房号/牌桌顶栏/头像/座次条/安全轮询（404→gone）/榜单加载。
 * 依赖：core.js（$/esc）、store.js（S）、http.js（apiPost/getKinv） */
import { $, esc, fmt } from './core.js';
import { S } from './store.js';
import { apiPost, getKinv } from './http.js';

/* ---------- rooms: spy / draw / duel ---------- */
/* 回调契约：cb(err, d)。err 是给用户看的中文串（服务端 `{error}` 或「连不上了」），
 * d 是解析后的响应体（err 非空时也可能带字段）；请求/解析真失败时 d 为 undefined。
 * 回调内再抛异常只会记 console，不会再回落成网络错误。 */
function roomPost(url,body,cb){
  // I-32：以前 cb 里抛出的代码异常会顺着同一条 .catch 落进「连不上了，稍后再试」，
  // 把 bug 伪装成网络故障（I-30 同根）。现在两段分开：回调异常单独记账到 console（真栈留着），
  // 不再冒充网络错误；只有请求/解析真失败才说连不上。
  apiPost(url,body)
    .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
    .then(function(res){
      var err=res.ok?null:(res.d.error||'出了点问题');
      try{ cb(err,res.d); }
      catch(e){ console.error('[roomPost] 回调抛异常（代码 bug，不是网络）'+url, e); }
    })
    .catch(function(e){ console.error('[roomPost] 请求或解析失败 '+url, e); cb('连不上了，稍后再试'); });
}
/* 房间状态条：id 找不到就静默返回（视图未渲染或已切走）；msg 空串会清空并去掉 ok/err 类。 */
function roomStatus(id,msg,isErr){
  var el=$(id); if(!el) return;
  el.textContent=msg||'';
  el.className='composer-status'+(isErr?' err':(msg?' ok':''));
}
/* 只认「已注册且 authed」的通行证昵称；匿名返回空串，让用户自己填名。 */
function presetName(){ return (S.PASS&&S.PASS.authed&&S.PASS.name)?S.PASS.name:''; }
/* 邀请文本 = 房间号 + 可点链接（origin+path + `?<game>=<code>`，有口令再带 `&k=`）。
 * `file:` 协议下不拼链接（本地打开必失效）；复制依次尝试 clipboard → execCommand → prompt 手抄，
 * 前一步失败静默降级。成功提示写进 `<game>Status`，调用前该状态条需已渲染。 */
function copyInvite(code,game){
  var link=location.protocol==='file:'?'':location.origin+location.pathname+'?'+game+'='+code+(getKinv()?'&k='+encodeURIComponent(getKinv()):'');
  var text='来玩个游戏，房间号 '+code+(link?' · 点这个直接进：'+link:'');
  function done(){ roomStatus(game+'Status','已复制，去粘贴'); }
  function fb(){
    var ta=document.createElement('textarea');
    ta.value=text; ta.style.position='fixed'; ta.style.opacity='0';
    document.body.appendChild(ta); ta.select();
    try{ document.execCommand('copy'); done(); }
    catch(e){ window.prompt('手动复制：', text); }
    document.body.removeChild(ta);
  }
  if(navigator.clipboard&&navigator.clipboard.writeText){ navigator.clipboard.writeText(text).then(done,fb); }
  else fb();
}
/* 局中暂离记录：独立于 gq-ddz / gq-mj 会话，退出后仍留一条回桌路径（I-07） */
/* 键为 `gq-<game>-away`，值 {room, token, name}。token 是座位凭证（等同密码），
 * 只存本机 localStorage；解析失败一律当「没有记录」。多标签页共用同一份，后写的覆盖前面的。 */
function awaySave(game,room,token,name){
  try{ localStorage.setItem('gq-'+game+'-away',JSON.stringify({room:room,token:token,name:name||''})); }catch(e){}
}
function awayLoad(game){
  try{ return JSON.parse(localStorage.getItem('gq-'+game+'-away')||'null'); }catch(e){ return null; }
}
function awayClear(game){ try{ localStorage.removeItem('gq-'+game+'-away'); }catch(e){} }
/* 回桌横幅 HTML，返回空串 = 没有可回的桌。
 * 只服务 ddz / mj：pfx 传其它值会回落到 mj 的记录（键仍是 gq-mj-away）。
 * 按钮 id 为 `<pfx>Back` / `<pfx>GiveUp`，由调用方绑事件；room 已 esc，新增字段同样要转义。 */
function awayBanner(pfx){
  var a=awayLoad(pfx==='ddz'?'ddz':'mj');
  if(!a||!a.room||!a.token) return '';
  return '<div class="g-away"><span class="txt">上一桌 <b>'+esc(a.room)+'</b> 还给你留着座位和手牌</span>'
    +'<button class="btn small" id="'+pfx+'Back">回到牌桌 →</button>'
    +'<button class="btn ghost small" id="'+pfx+'GiveUp">放弃座位</button></div>';
}
/* 开新桌 / 放弃座位：给旧座位补一个真正的离场，别留个永远被代打的幽灵 */
/* 不带 mode → 服务端按 active 处理：大厅/已结束的房直接移除座位，局中则只标 left（座位交给代打）。
 * 收到 err 也不重试：目的是尽量清掉幽灵座位，失败时本地记录照样删除。 */
function awayAbandon(game,keepRoom){
  var a=awayLoad(game);
  // keepRoom：刚从这一桌正常续坐回来，别再补一刀离场把 left 位重新打上
  if(a&&a.room&&a.token&&String(a.room)!==String(keepRoom||''))
    roomPost('/api/room/leave',{game:game,room:a.room,token:a.token},function(){});
  awayClear(game);
}
/* 回桌：带原 token 走 join，服务端 force-resume 清掉 left 位并交还手牌（I-07） */
/* 回桌：带旧 token join，服务端据 token 续坐（清 left 位、交还手牌）。
 * err（桌已散）与 spectator（本局已结束、座位不再保留）都清记录并重渲染；
 * 成功才调用 setSession（把新 room/token 落进调用方的会话状态）。回调形状同 roomPost 的 `(err,d)`。 */
function awayBack(game,statusId,setSession,render){
  var a=awayLoad(game);
  if(!a||!a.room||!a.token){ awayClear(game); render(); return; }
  roomPost('/api/'+game+'/join',{
    room:a.room,name:a.name||presetName()||'玩家',token:a.token,
    pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig
  },function(err,d){
    if(err){ awayClear(game); render(); roomStatus(statusId,'那桌已经散了：'+err,true); return; }
    if(d.spectator){ awayClear(game); render(); roomStatus(statusId,'这桌已经结束，座位不再保留，可以观战',true); return; }
    setSession(d.room||a.room,d.token||a.token);
    awayClear(game); render();
  });
}
/* 大厅模板：o = {title, sub, backHtml, pfx, urlCode, lb:{title,sub,rows}}。
 * 除 o.urlCode 外，o.title / o.sub / o.backHtml / lb.* 都直接拼进 HTML，
 * 只能传代码内常量或已转义片段；要放服务端文本必须在调用方先 esc。
 * 元素 id 约定：`<pfx>Name` / `<pfx>Code` / `<pfx>Create` / `<pfx>Join` / `<pfx>Status`。 */
function roomLobbyHtml(o){
  var lb=o.lb?'<div class="lb" style="margin-top:20px"><div class="lb-head"><b>'+o.lb.title+'</b><span>'+o.lb.sub+'</span></div>'
    +'<div id="'+o.lb.rows+'"><div class="empty">加载中…</div></div></div>':'';
  return '<div class="section-title">'+o.title+'</div>'
    +'<p class="section-sub room-lobby-sub">'+o.sub+'</p>'
    +(o.backHtml||'')
    +'<div class="g-lobby">'
    +'<input id="'+o.pfx+'Name" maxlength="16" placeholder="先起个名（16 字内）">'
    +'<div class="g-form-row"><button class="btn primary" id="'+o.pfx+'Create">开新房 →</button></div>'
    +'<div class="g-form-row"><input id="'+o.pfx+'Code" class="g-code-in" maxlength="4" inputmode="numeric" placeholder="房间号">'
    +'<button class="btn" id="'+o.pfx+'Join">进房 →</button></div>'
    +'<div class="composer-status" id="'+o.pfx+'Status"></div>'
    +(o.urlCode?'<div class="hint">链接里带了房间号 <b class="mono">'+esc(o.urlCode)+'</b>，填个名就能进。</div>':'')
    +'</div>'+lb;
}
/* 只从 `?<game>=` 里取 4 位数字房号（邀请链接的固定形状），其它位置/位数不认；没匹配回空串。 */
function roomUrlCode(game){
  var m=location.search.match(new RegExp('[?&]'+game+'=(\\d{4})'));
  return m?m[1]:'';
}
/* 牌桌顶栏：st.code 已 esc；data-rcode 与显示同值，复制交给下面的全局 click 委托。 */
function roomTopHtml(game,st,copyLabel){
  return '<div class="g-roomline"><span class="tag">房间</span><b class="g-code mono">'+esc(st.code)+'</b>'
    +'<button class="btn small ghost" data-rcopy="'+game+'" data-rcode="'+esc(st.code)+'">'+(copyLabel||'复制邀请')+'</button></div>';
}
/* src 直接取 S.STK[av].file（/api/stickers 下发的服务端数据，这里不再转义/校验），
 * av 是贴纸 id 而非 URL；alt="" 当装饰图，名字由 seatNameHtml 提供给读屏。 */
function avImg(av,name){
  /* 对局/大厅的小头像（I-03）：av 是贴纸 id，没设就兜底昵称首字 */
  if(av&&S.STK[av]) return '<img class="pav" src="'+S.STK[av].file+'" alt="">';
  return '<span class="pav pav-n">'+esc((name||'?').slice(0,1))+'</span>';
}
function seatPubAttr(p){
  /* 整颗 chip 都能点（I-31②）：名字本身在手机上只有 ~28px 高，命中太小；
     点头像 / 点名字 / 点「· 8 张」都该开档案。匿名通行证（pid=null）不加属性，
     全局 [data-pub] 委托自然命不中 → 保持死文本，不显示手型。 */
  return (p && p.pid) ? ' data-pub="' + esc(p.pid) + '"' : '';
}
/* ---- 荣誉标识（2026-11-15，后台专属：ops.py honor 授予）----
 * 服务端下发的 h = {c:颜色令牌, pre:前缀glyph, post:后缀glyph, t:称号}，
 * 令牌与字符都已过白名单；这里仍对各字符串 esc（双保险）。
 * 没配荣誉（h 为空）= 输出与以前逐字符一致。颜色只上名字本身，不整行染色。 */
var HONOR_C = { amber: 1, violet: 1, mint: 1, sky: 1, rose: 1,
                bronze: 1, silver: 1, gold: 1, rainbow: 1 };
function honorClass(h) { return (h && HONOR_C[h.c]) ? (' nmc-' + h.c) : ''; }
function honorTitle(h, np) {
  var bits = [];
  if (np) bits.push(np);
  if (h && h.t) bits.push(h.t);
  return bits.length ? (' title="' + esc(bits.join(' · ')) + '"') : '';
}
function honorText(name, h) {
  var s = esc(name == null ? '' : name);
  if (!h) return s;
  if (h.pre) s = '<i class="nm-sym">' + esc(h.pre) + '</i>' + s;
  if (h.post) s = s + '<i class="nm-sym">' + esc(h.post) + '</i>';
  return s;
}
/* 通用名字输出（留言板 / 榜单 / 档案等文字场景）：只包一层颜色 span，不改外层结构。 */
function nameHtml(name, h) {
  var t = honorText(name, h), cls = honorClass(h);
  if (!cls) return (h && h.t) ? ('<span title="' + esc(h.t) + '">' + t + '</span>') : t;
  return '<span class="nm' + cls + '"' + ((h && h.t) ? (' title="' + esc(h.t) + '"') : '') + '>' + t + '</span>';
}
/* 战报是纯文本快照（"小凛 在五子棋赢了 3 局"），名字混在句子中间，没法整体套装饰。
 * 这里只把**第一处**出现的「本人当前名」换成装饰后的名字，其余字原样 esc：
 * - 名字对不上（改名后的旧战报、文本里根本没这个人）→ 退回纯文本，跟以前一样
 * - 名字前后紧挨字母/数字/下划线时不动（"小凛2"、"a小凛" 不算提到他）
 * - 只换第一处：战报的主体名在句首；句中另一方的名字没有各自的 h，保持纯文本
 * esc 顺序：先切分再各自 esc，装饰段本身由 nameHtml 内部 esc，不存在二次转义。 */
function nameInText(text, nm, h) {
  var t = String(text == null ? '' : text), n = String(nm == null ? '' : nm);
  if (!h || !n) return esc(t);
  var i = t.indexOf(n);
  if (i < 0) return esc(t);
  var before = i > 0 ? t.charAt(i - 1) : '';
  var after = t.charAt(i + n.length);
  if (/[0-9A-Za-z_]/.test(before) || /[0-9A-Za-z_]/.test(after)) return esc(t);
  return esc(t.slice(0, i)) + nameHtml(n, h) + esc(t.slice(i + n.length));
}
/* 座位名字：np 是服务端已佩戴的铭牌名（未解锁/未佩戴不下发）；h 是后台荣誉标识。
 * 荣誉颜色优先于铭牌金色（二选一，避免两种装饰打架），称号与铭牌名一起进 tooltip。 */
function seatNameHtml(p) {
  /* 座位上的名字（I-31②③）：有 pid 就挂 data-pub —— 点开档案的全局委托早就在（boot.js 的 [data-pub]）；
     戴了铭牌（np 有值）加金色；有荣誉标识（h）按颜色/符号渲染。
     匿名通行证 pid=null = 没有档案可看，保持死文本，不显示手型也不响应点击。 */
  var h = p.h;
  var cls = 'seat-nm' + (honorClass(h) || (p.np ? ' np' : ''));
  var tt = honorTitle(h, p.np);
  var t = honorText(p.name || '无名氏', h);
  if (p.pid) return '<span class="' + cls + ' pub" data-pub="' + esc(p.pid) + '"' + tt + '>' + t + '</span>';
  return '<span class="' + cls + '"' + tt + '>' + t + '</span>';
}
/* 座位条：list 元素来自服务端（房间状态每拍或大厅接口），形如 {name, av, pid, np, here}，
 * 字段不一定都齐。cls(p) 由调用方给状态类（离线 / 出局 / 当前行动），这里不判断。 */
function roomPlayersHtml(list,cls){
  return '<div class="rchips">'+list.map(function(p){
    return '<span class="rchip '+cls(p)+'"'+seatPubAttr(p)+'">'+(p.here?'':'<i></i>')+avImg(p.av,p.name)+seatNameHtml(p)+'</span>';
  }).join('')+'</div>';
}
/* 全站复制委托：任何带 data-rcopy + data-rcode 的按钮（含后插入的）都走 copyInvite，
 * 各视图不必自己绑；e.target 可能是文本节点，先判 closest 存在。 */
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  var rc=e.target.closest('[data-rcopy]');
  if(rc){ copyInvite(rc.getAttribute('data-rcode'),rc.getAttribute('data-rcopy')); }
});

/* 一次性 GET：只有 404 算 gone=true（房间被回收，正常终态，别弹「连不上了」）；
 * 其它失败给 (null,false)，调用方保留上一帧继续轮询。
 * 本函数不排下一拍——节奏由调用方的 setInterval + `S.view` / document.hidden 守卫控制。 */
function roomPollSafe(url,cb){
  fetch(url)
    .then(function(r){ if(r.status===404) throw {gone:true}; return r.json(); })
    .then(function(d){ cb(d,false); })
    .catch(function(e){ cb(null,!!(e&&e.gone)); });
}

/* extra 原样拼在 URL 尾（如 '&span=week'），编码由调用方负责；
 * fmt(row,i) 必须返回 HTML 且自行 esc（名字是用户输入），这里不做转义。
 * d.rows 缺省当空数组；请求失败写一行「榜单加载失败」，不重试。 */
function loadLeaderboard(board,elId,fmt,extra){
  var el=$(elId); if(!el) return;
  fetch('/api/leaderboard?board='+board+(extra||'')).then(function(r){ return r.json(); }).then(function(d){
    var rows=d.rows||[];
    el.innerHTML=rows.length?rows.map(function(x,i){ return fmt(x,i); }).join(''):'<div class="empty">还没有数据，等着被写上第一批。</div>';
  }).catch(function(){ el.innerHTML='<div class="hint">榜单加载失败 · 稍后刷新页面重试，不影响游玩</div>'; });
}

/* 顶栏积分药丸：全站唯一的写 S.PTS + 刷顶栏入口（原先只在 boot.js 里，
   扫雷拆出去后调不到 → 通关分支 ReferenceError 被 roomPost 的 catch 吞成「连不上了」） */
/* 入参必须是服务端返回的积分（不是本地加出来的数）；pill 存在才写 ptsVal，
 * 而 ptsVal 不判空——两个顶栏 id 必须同时在 DOM 里，否则这里会抛错。 */
function ptsSet(v){
  S.PTS=v;
  var pill=$('ptsPill');
  if(pill){ pill.hidden=false; $('ptsVal').textContent=fmt(S.PTS); }
}

export { roomPost, roomStatus, presetName, copyInvite, awaySave, awayLoad, awayClear,
         awayBanner, awayAbandon, awayBack, roomLobbyHtml, roomUrlCode, roomTopHtml,
         avImg, roomPlayersHtml, seatNameHtml, seatPubAttr, roomPollSafe, loadLeaderboard, ptsSet,
         nameHtml, nameInText };
