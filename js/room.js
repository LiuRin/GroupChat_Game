/* room.js — 前端拆分步 5：共享房壳（spy/draw/duel/ddz/mj/gomoku 六游戏共用）
 * 从 boot.js 逐字迁出（2026-11-06）：房间请求/状态条/邀请复制/局中暂离回桌（I-07）/大厅模板/
 * URL 房号/牌桌顶栏/头像/座次条/安全轮询（404→gone）/榜单加载。
 * 依赖：core.js（$/esc）、store.js（S）、http.js（apiPost/getKinv） */
import { $, esc } from './core.js';
import { S } from './store.js';
import { apiPost, getKinv } from './http.js';

/* ---------- rooms: spy / draw / duel ---------- */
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
function roomStatus(id,msg,isErr){
  var el=$(id); if(!el) return;
  el.textContent=msg||'';
  el.className='composer-status'+(isErr?' err':(msg?' ok':''));
}
function presetName(){ return (S.PASS&&S.PASS.authed&&S.PASS.name)?S.PASS.name:''; }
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
function awaySave(game,room,token,name){
  try{ localStorage.setItem('gq-'+game+'-away',JSON.stringify({room:room,token:token,name:name||''})); }catch(e){}
}
function awayLoad(game){
  try{ return JSON.parse(localStorage.getItem('gq-'+game+'-away')||'null'); }catch(e){ return null; }
}
function awayClear(game){ try{ localStorage.removeItem('gq-'+game+'-away'); }catch(e){} }
function awayBanner(pfx){
  var a=awayLoad(pfx==='ddz'?'ddz':'mj');
  if(!a||!a.room||!a.token) return '';
  return '<div class="g-away"><span class="txt">上一桌 <b>'+esc(a.room)+'</b> 还给你留着座位和手牌</span>'
    +'<button class="btn small" id="'+pfx+'Back">回到牌桌 →</button>'
    +'<button class="btn ghost small" id="'+pfx+'GiveUp">放弃座位</button></div>';
}
/* 开新桌 / 放弃座位：给旧座位补一个真正的离场，别留个永远被代打的幽灵 */
function awayAbandon(game,keepRoom){
  var a=awayLoad(game);
  // keepRoom：刚从这一桌正常续坐回来，别再补一刀离场把 left 位重新打上
  if(a&&a.room&&a.token&&String(a.room)!==String(keepRoom||''))
    roomPost('/api/room/leave',{game:game,room:a.room,token:a.token},function(){});
  awayClear(game);
}
/* 回桌：带原 token 走 join，服务端 force-resume 清掉 left 位并交还手牌（I-07） */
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
function roomUrlCode(game){
  var m=location.search.match(new RegExp('[?&]'+game+'=(\\d{4})'));
  return m?m[1]:'';
}
function roomTopHtml(game,st,copyLabel){
  return '<div class="g-roomline"><span class="tag">ROOM</span><b class="g-code mono">'+esc(st.code)+'</b>'
    +'<button class="btn small ghost" data-rcopy="'+game+'" data-rcode="'+esc(st.code)+'">'+(copyLabel||'复制邀请')+'</button></div>';
}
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
function seatNameHtml(p){
  /* 座位上的名字（I-31②③）：有 pid 就挂 data-pub —— 点开档案的全局委托早就在（boot.js 的 [data-pub]）；
     戴了铭牌（np 有值，服务端只下发已解锁且已佩戴的那条）加金色。
     匿名通行证 pid=null = 没有档案可看，保持死文本，不显示手型也不响应点击。 */
  var t=esc(p.name||'无名氏');
  if(p.pid) return '<span class="seat-nm pub'+(p.np?' np':'')+'" data-pub="'+esc(p.pid)+'" title="'+esc(p.np||'')+'">'+t+'</span>';
  return '<span class="seat-nm'+(p.np?' np':'')+'">'+t+'</span>';
}
function roomPlayersHtml(list,cls){
  return '<div class="rchips">'+list.map(function(p){
    return '<span class="rchip '+cls(p)+'"'+seatPubAttr(p)+'">'+(p.here?'':'<i></i>')+avImg(p.av,p.name)+seatNameHtml(p)+'</span>';
  }).join('')+'</div>';
}
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  var rc=e.target.closest('[data-rcopy]');
  if(rc){ copyInvite(rc.getAttribute('data-rcode'),rc.getAttribute('data-rcopy')); }
});

function roomPollSafe(url,cb){
  fetch(url)
    .then(function(r){ if(r.status===404) throw {gone:true}; return r.json(); })
    .then(function(d){ cb(d,false); })
    .catch(function(e){ cb(null,!!(e&&e.gone)); });
}

function loadLeaderboard(board,elId,fmt,extra){
  var el=$(elId); if(!el) return;
  fetch('/api/leaderboard?board='+board+(extra||'')).then(function(r){ return r.json(); }).then(function(d){
    var rows=d.rows||[];
    el.innerHTML=rows.length?rows.map(function(x,i){ return fmt(x,i); }).join(''):'<div class="empty">还没有数据，等着被写上第一批。</div>';
  }).catch(function(){ el.innerHTML='<div class="hint">榜单加载失败</div>'; });
}

/* 顶栏积分药丸：全站唯一的写 S.PTS + 刷顶栏入口（原先只在 boot.js 里，
   扫雷拆出去后调不到 → 通关分支 ReferenceError 被 roomPost 的 catch 吞成「连不上了」） */
function ptsSet(v){
  S.PTS=v;
  var pill=$('ptsPill');
  if(pill){ pill.hidden=false; $('ptsVal').textContent=S.PTS; }
}

export { roomPost, roomStatus, presetName, copyInvite, awaySave, awayLoad, awayClear,
         awayBanner, awayAbandon, awayBack, roomLobbyHtml, roomUrlCode, roomTopHtml,
         avImg, roomPlayersHtml, seatNameHtml, seatPubAttr, roomPollSafe, loadLeaderboard, ptsSet };
