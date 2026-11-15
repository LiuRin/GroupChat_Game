/* boot.js — 应用主体：视图路由 + 各功能/游戏逻辑（前端拆分 0–3 步后的形状）
 * 原始内容 = index.html 内联脚本逐字迁入（2026-11-06）；
 * 步 1-2 抽出 core.js/http.js，步 3 共享状态收编 store.js（S.xxx，415 处限定替换）。
 * 施工图与坑清单见 docs/PLAN-frontend-split.md */

// 本文件最容易踩的三处（细节点就近标注）：
// ① 视图切换的唯一入口是 showView：停轮询、切 panel、按视图拉数据都在那一处，见其上方注释。
// ② 服务端/用户文本进 innerHTML 前必须 esc（唯一转义口 js/core.js），data-* 属性值同样要 esc。
// ③ pass/sig 是身份本体（HMAC，无过期、不可吊销），拿到 sig 就等于拿到这个通行证，别乱写日志。
// 本文件只碰 gq-k/gq-quiz-progress/gq-owned/gq-pass/gq-hb-grabbed/gq-rx-progress/gq-duel/gq-draw；
// 其余游戏键（gq-spy/gq-ddz/gq-mj/gq-*-away）在各自模块里读写。
import { S } from './store.js';
import { roomPost, roomStatus, presetName, copyInvite, awaySave, awayLoad, awayClear,
         awayBanner, awayAbandon, awayBack, roomLobbyHtml, roomUrlCode, roomTopHtml,
         avImg, roomPlayersHtml, seatNameHtml, seatPubAttr, roomPollSafe, loadLeaderboard, ptsSet,
         nameHtml as hname, nameInText } from './room.js';
import { MJ, mjStopPoll, mjFetch, renderMj, mjSave } from './mj.js';
import { DDZ, ddzStopPoll, ddzFetch, renderDdz, ddzSave } from './ddz.js';
import { LIAR, liarStopPoll, liarFetch, renderLiar, liarSave } from './liar.js';
import { renderRogue } from './rogue.js';
import { BK, bkStop, renderBreakout } from './breakout.js';
import { LL, lianliStopPoll, lianliFetch, renderLianli, lianliSave } from './lianli.js';
import { SK, stocksStopPoll, stocksFetch, renderStocks } from './stocks.js';
import { SK2, stocks2StopPoll, stocks2Fetch, renderStocks2 } from './stocks2.js';
import { MN, renderMines } from './mines.js';
import { G, gStopPoll, gFetchState, gSetupCanvas, gBeaconLeave, gAutoJoin,
         renderGomoku, gSetBootRefresh, gSetAIEntry, gAction } from './gomoku.js';
import { renderGomokuAI, gaiStopPoll, gaiSetBack, gaiSetBootRefresh } from './gomokuai.js';
import { SPY, spyStopPoll, spyFetch, renderSpy, spySave, spySetBootRefresh } from './spy.js';
gSetBootRefresh(passBoot);  // 五子棋结算后刷新顶栏（hook 注入，见 js/gomoku.js 头注）
gaiSetBootRefresh(passBoot);        // 人机局结算同样刷顶栏
gSetAIEntry(renderGomokuAI);        // 五子棋大厅「单挑 AI」入口
gaiSetBack(renderGomoku);           // AI 面板「回到对战大厅」
spySetBootRefresh(passBoot);  // 卧底结算同款（见 js/spy.js 头注）
import { soloPost, livesStr, soloLb, soloOver } from './solo.js';
import { NM, renderNum, numStop } from './num.js';
// R = 反应测试的整局状态（单人、无房间）：state 直接决定面板文案（idle/wait/go/foul/round/result）；
// token=服务端开局凭证（提交榜单时回传，服务端靠它反查是不是真等到绿灯）；
// t0=绿灯时刻的 performance.now()，times=各轮毫秒、last=最近一轮、ms=平均、round=当前第几轮；
// fouls=抢跑累计（>5 整局作废 → void），done=两个榜是否都已提交（同一轮双榜各只能上一次）。
var R={state:'idle',token:null,t0:0,ms:0,timer:null,round:0,times:[],last:0,fouls:0,void:false,done:{}};
var R_ROUNDS=5;  // 连测 5 轮取平均：单次自报一条假数据再也上不了榜
function rAvg(){ var s=R.times.reduce(function(a,b){ return a+b; },0); return R.times.length?Math.round(s/R.times.length):0; }
// invite code travels with the link (?k=); remembered so copied invites carry it
// （第 2 步：KINV 存取与自愈收进 js/http.js，这里做 localStorage/URL 双路初始化）
try{ setKinv(localStorage.getItem('gq-k')||''); }catch(e){}
(function(){ var m=location.search.match(/[?&]k=([^&]+)/);
  if(m){ try{ setKinv(decodeURIComponent(m[1])); localStorage.setItem('gq-k',getKinv()); }catch(e){} }
  if(/[?&]k=/.test(location.search)){
    // 口令已进 localStorage，把地址栏清干净（服务端 303 现在会保留 k 到落地页）
    try{ var q=location.search.slice(1).split('&').filter(function(x){ return x && !/^k=/.test(x); });
      history.replaceState(null,'',location.pathname+(q.length?'?'+q.join('&'):'')); }catch(e){}
  } })();
// gq-k = 进站口令（群邀请码），明文存 localStorage：它只用来过门禁、并让复制出的邀请链接带上 k，
// 不等于通行证身份；为空时 healGateCode() 会用已有 gate cookie 向服务端补一份。
healGateCode();

/* ---------- 基础工具（第 1 步迁至 js/core.js） / 请求层（第 2 步迁至 js/http.js） ---------- */
import { $, esc, pad, fmt, toastPts, toastGrant, restoreFocusAfter, notify } from './core.js';
import { confirmAction, toastErr, toastOk, toastInfo } from './ui.js';
import { gjson, apiPost, setKinv, getKinv, healGateCode } from './http.js';
import { syncAch, syncHonor, renderTicker } from './achfx.js';
import { renderNotices } from './notice.js';

function poolOf(lane){ return S.TYPES.filter(function(t){ return t.lane===lane; }); }
function byId(id){ return S.TYPES.filter(function(t){ return t.id===id; })[0]; }

/* ---------- navigation ---------- */
// composer 是同一个 DOM 节点在两个视图间搬家（home ↔ board），不重建：
// 草稿、已选表情、光标都跟着走，所以这里只改挂载点与提示文案。
function mountComposer(where){
  var c=$('composer'), target=$(where+'Composer');
  c.hidden=false;
  if(c.parentNode!==target) target.appendChild(c);
  $('composerNote').textContent = where==='home'
    ? '不带角色认领的话，会直接出现在下面'
    : '认领了角色的话，会归到下面对应的类型里';
  renderClaimChip();
}
// showView 是唯一路由入口，固定顺序不能改：
//   ① 记 prev 并写 S.view（各游戏轮询的守卫都读它）→ ② 让离开的单人局收工（soloAbandon）
//   → ③ 停掉所有「不是当前视图」的轮询 → ④ 切各 panel 的 hidden → ⑤ 按视图拉数据。
// 轮询归属：gomoku/spy/ddz/mj 的 poll 在各自 js/*.js（本文件只 import 了它们的 Stop）；
//   draw/duel 的 poll 在本文件；另有几个常驻 setInterval（红包心跳 10s、红包倒计时 500ms、
//   spy 描述倒计时 500ms）刻意不随视图停，它们只改单个节点、不发请求。
// 新增游戏若不在③补一行 Stop，切走后它仍会继续轮询（document.hidden 只是后备守卫）。
/* 红包大横幅的「安静视图」白名单：只在首页 / 留言板 / 个人资料这类「看」的页面弹横幅；
   进任何玩法（尤其扫雷）就给 body 挂 hb-quiet，让横幅彻底不占屏，只保留右下角浮标。
   起因（2026-11-15 用户报障）：群友用浏览器 200% 缩放玩扫雷时，横幅盖住棋盘上半屏，
   想点格子却点到横幅上，容易误点到雷。 */
var HB_QUIET_VIEWS={quiz:1,reaction:1,gacha:1,gomoku:1,spy:1,draw:1,duel:1,chimp:1,num:1,seq:1,
  mines:1,hb:1,ddz:1,mj:1,lianli:1,stocks:1,liar:1,rogue:1};
function showView(v){
  /* 白名单守卫：S.VIEWS 是唯一合法视图集（与 `#view-<id>` 一一对应）。
     脏 localStorage（如旧版「最近玩过」记过 gomokuai）/ 手拼链接不该造出全屏空白页。 */
  if(S.VIEWS.indexOf(v)<0) v='home';
  var prev=S.view; S.view=v;
  if(prev!==v) soloAbandon(prev);
  if(v!=='gomoku'){ gStopPoll(); gaiStopPoll(); }   // gomoku 视图挂两块面板（PvP+人机），一起停
  if(v!=='spy') spyStopPoll();
  if(v!=='breakout') bkStop();
  if(v!=='draw') drwStopPoll();
  if(v!=='duel') dulStopPoll();
  if(v!=='ddz') ddzStopPoll();
  if(v!=='liar') liarStopPoll();
  if(v!=='lianli') lianliStopPoll();
  if(v!=='stocks') stocksStopPoll();
  if(v!=='stocks2') stocks2StopPoll();
  if(v!=='mj') mjStopPoll();
  if(v!=='seq') seqStop();
  if(v!=='num') numStop();
  // 这里只切 hidden 与重放入场动画，不清任何业务状态（状态由各 render*/Stop 自己管）；
  // 所以凡是有定时器的视图，必须靠上面那排 Stop 把定时器收干净。
  S.VIEWS.forEach(function(k){
    var el=$('view-'+k);
    el.hidden=(k!==v);
    if(k===v){ el.style.animation='none'; void el.offsetWidth; el.style.animation=''; }
  });
  /* 红包横幅只在「看」的页面出现（见 HB_QUIET_VIEWS 注释）；右下角浮标不受影响 */
  document.body.classList.toggle('hb-quiet',!!HB_QUIET_VIEWS[v]);
  if(v==='home'){ mountComposer('home'); renderFeed(); renderPtsBoard(); renderMyCard(); fetchReports(); renderHomeResume(); }
  else if(v==='board'){ mountComposer('board'); loadBoard(); }
  else if(v==='reaction'){ loadScores(); loadLeaderboard('rx','rxCareerRows',function(x){
    return '<div class="d-item"><b>'+hname(x.name,x.h)+'</b>最快 '+x.ms+' ms · '+esc(x.tier)+'</div>';
  }); loadLeaderboard('rx&span=week','lbWeekRows',function(x){
    return '<div class="d-item"><b>'+hname(x.name,x.h)+'</b>本周最快 '+x.ms+' ms</div>';
  }); }
  else if(v==='gacha'){ renderDex();
    loadLeaderboard('luck','luckRows',function(x){
      return '<div class="d-item"><b>'+hname(x.name,x.h)+'</b>'+x.n+' 抽 '+x.ssr+' SSR · 欧气指数 '+x.idx+'</div>';
    });
    loadLeaderboard('luck','luckChouRows',function(x){   // I-27 非酋榜：服务端 idx 升序
      var poor=(x.ssr===0)?' · 颗粒无收':'';
      return '<div class="d-item"><b>'+hname(x.name,x.h)+'</b>'+x.n+' 抽 '+x.ssr+' SSR · 欧气指数 '+x.idx+poor+'</div>';
    },'&side=chou');
  }
  else if(v==='gomoku') renderGomoku();
  else if(v==='spy') renderSpy();
  else if(v==='quiz'){
    // I-20 补丁：进小测视图时重估一次——boot 时刻 quizHome 跑在 passBoot 之前
    //（PASS 未就绪），恢复结果卡的分支永远进不去。中途重测不重置（S.idx>0 = 进行中）
    if(!S.idx&&!S.quizAnswers.length) quizHome();   // A-19：进行中不重进恢复
  }
  // 注意：`v==='spy'` 上面已经判过一次，这一支永远走不到（合并残留）；
  // 逻辑照旧不改，只提醒别把新逻辑只加在这条死分支上。
  else if(v==='spy') renderSpy();
  else if(v==='draw') renderDraw();
  else if(v==='duel') renderDuel();
  else if(v==='seq'){ seqStop(); renderSeq(); }
  else if(v==='chimp') renderChimp();
  else if(v==='num') renderNum();
  else if(v==='mines') renderMines();
  else if(v==='hb') renderHb();
  else if(v==='ddz') renderDdz();
  else if(v==='liar') renderLiar();
  else if(v==='rogue') renderRogue();
  else if(v==='breakout') renderBreakout();
  else if(v==='lianli') renderLianli();
  else if(v==='stocks') renderStocks();
  else if(v==='stocks2') renderStocks2();
  else if(v==='mj') renderMj();
  else if(v==='profile') renderProfile();
  window.scrollTo({top:0,behavior:'smooth'});
  /* 2026-11-15：视图切换广播 + 「最近玩过」记录。
     广播给共享组件用（cover.js 据此判首次/回访、收紧凑条），不在 showView 里各写一份；
     记录只认真实访问（showView 是唯一路由入口），不伪造来源。 */
  if(prev!==v) recentPush(v);
  try{ document.dispatchEvent(new CustomEvent('gq-view',{detail:{view:v,prev:prev}})); }catch(e){}
}

/* 步 4（收缩版）：切回前台立刻拉一次当前房态，消除回屏后最长一个轮询周期（0.5–2s）的状态盲区。
 * 原方案的 poll.js 工厂不做——查证：六处房间轮询均已自带 `S.view!=='x'||document.hidden` 守卫
 * （切后台零网络流量），统一工厂只会新增一个六游戏共用的编辑冲突面，与多 agent 并行目标相反。
 * 心跳 hbLoop 不暂停（在线人数语义）；MN 计时器/hbTick 是本地逻辑，与网络无关。 */
document.addEventListener('visibilitychange', function(){
  if(document.hidden) return;
  if(S.view==='gomoku'&&G.room) gFetchState(true);
  else if(S.view==='spy'&&SPY.room) spyFetch(true);
  else if(S.view==='draw'&&DRW.room) drwFetch();
  else if(S.view==='duel'&&DUL.room) dulFetch(true);
  else if(S.view==='ddz'&&DDZ.room) ddzFetch();
  else if(S.view==='liar'&&LIAR.room) liarFetch();
  else if(S.view==='lianli'&&LL.room) lianliFetch();
  else if(S.view==='stocks') stocksFetch();
  else if(S.view==='stocks2') stocks2Fetch();
  else if(S.view==='mj'&&MJ.room) mjFetch();
});
// 全局点击委托：把卡片上的 data-* 翻译成动作，命中即 return。
// 同一元素同时带多个 data-* 时，以本表自上而下的顺序为准（先判的赢）。
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  if(e.target.id==='typeModal'){ closeTypeDetail(); return; }
  if(e.target.id==='pubModal'){ $('pubModal').hidden=true; return; }
  var pb=e.target.closest('[data-pub]');
  if(pb){ showPub(pb.getAttribute('data-pub')); return; }
  var wr=e.target.closest('[data-wear]');
  if(wr){ wearAch(wr.getAttribute('data-wear'),!wr.classList.contains('on')); return; }
  var em=e.target.closest('[data-edit-msg]');
  if(em){ S.editingMsg=em.getAttribute('data-edit-msg'); S.editingCmt=null; renderBoard(); return; }
  var dm=e.target.closest('[data-del-msg]');
  if(dm){ msgDel(dm.getAttribute('data-del-msg')); return; }
  var lk=e.target.closest('[data-like]');
  if(lk){ likePost(lk.getAttribute('data-like')); return; }
  var sm=e.target.closest('[data-save-msg]');
  if(sm){ var bi=$('me-'+sm.getAttribute('data-save-msg')); msgEdit(sm.getAttribute('data-save-msg'), bi?bi.value:''); return; }
  var ec=e.target.closest('[data-edit-cmt]');
  if(ec){ S.editingCmt=ec.getAttribute('data-edit-cmt'); S.editingMsg=null; renderBoard(); return; }
  var dc=e.target.closest('[data-del-cmt]');
  if(dc){ cmtDel(dc.getAttribute('data-del-cmt')); return; }
  var sc=e.target.closest('[data-save-cmt]');
  if(sc){ var bj=$('ce-'+sc.getAttribute('data-save-cmt')); cmtEdit(sc.getAttribute('data-save-cmt'), bj?bj.value:''); return; }
  var ce3=e.target.closest('[data-cancel-edit]');
  if(ce3){ S.editingMsg=null; S.editingCmt=null; renderBoard(); return; }
  var g=e.target.closest('[data-go]');
  if(g){ showView(g.getAttribute('data-go')); return; }
  var gv=e.target.closest('[data-g]');
  if(gv){ gAction(gv.getAttribute('data-g'),gv); return; }
  var ty=e.target.closest('[data-type]');
  if(ty){ showTypeDetail(ty.getAttribute('data-type')); return; }
  // 效果行点击=展开/收起两行截断（2026-11-15 抽卡展示改造）；先于 data-sticker 处理，
  // 这样图鉴格里的效果行可以原地看全，不会顺手把整张卡的详情页顶出来。
  var gf=e.target.closest('.gfx[data-gfx]');
  if(gf){ e.preventDefault(); e.stopPropagation(); gf.classList.toggle('open'); return; }
  var st=e.target.closest('[data-sticker]');
  if(st){ showSticker(st.getAttribute('data-sticker')); return; }
  var or=e.target.closest('[data-open-reply]');
  if(or){ S.claimCard=null; S.openReplies[or.getAttribute('data-open-reply')]=true; showView('board'); return; }
  var rp=e.target.closest('[data-reply]');
  if(rp){ var rid=rp.getAttribute('data-reply'); S.openReplies[rid]=!S.openReplies[rid]; renderBoard(); return; }
  var rkp=e.target.closest('[data-rstk-pick]');
  if(rkp){ var rkm=rkp.getAttribute('data-mid'), rks=rkp.getAttribute('data-rstk-pick');
    S.replyStk[rkm]=(S.replyStk[rkm]===rks)?'':rks; replyStkPaint(rkm); return; }
  var rk=e.target.closest('[data-rstk]');
  if(rk){ replyStkToggle(rk.getAttribute('data-rstk')); return; }
  var sr=e.target.closest('[data-send-reply]');
  if(sr){ submitReply(sr.getAttribute('data-send-reply')); return; }
});
document.addEventListener('keydown',function(e){
  if(e.key!=='Escape') return;
  closeTypeDetail(); $('pubModal').hidden=true;
});

/* ---------- type detail ---------- */
// 类型说明弹窗整块重建：t.* 来自 data/personalities.json（静态配置，可信，故 color 直接进 style）；
// 将来若允许用户自定义卡面，color/name/subtitle 都必须先 esc。
function showTypeDetail(id){
  var t=byId(id); if(!t) return;
  var hidden=S.HIDDEN.indexOf(id)>=0;
  $('typeModal').innerHTML='<div class="tm-card" style="--accent:'+t.color+'">'
    +'<button class="tm-close" id="tmClose">×</button>'
    +'<div class="rc-label">'+(t.lane==='hook'?'群像卡 / 时间被什么勾走':'签名卡 / 群里怎么发言')+'</div>'
    +'<div class="tm-title"><span class="rc-dot"></span>'+esc(t.name)+'</div>'
    +'<div class="tm-sub">'+esc(t.subtitle)+'</div>'
    +'<div class="rc-label">这张卡在说什么</div>'
    +'<div class="rc-note">'+esc(hidden?t.fallback:t.note)+'</div>'
    +(t.crowd&&!hidden?'<div class="rc-crowd">'+esc(t.crowd)+'</div>':'')
    +'<div class="rc-badges"><span class="badge">'+esc(t.badge)+'</span><span class="rc-flair">'+esc(t.flair)+'</span></div>'
    +'<div class="tm-foot">'+(hidden?'这张速写已被收起，上面是抽象描述。':'点外面或按 Esc 关闭')+'</div>'
    +'</div>';
  $('typeModal').hidden=false;
  $('tmClose').onclick=closeTypeDetail;
}
function closeTypeDetail(){ $('typeModal').hidden=true; flushRegWaiters(); }

/* ---------- composer / feed ---------- */
function renderClaimChip(){
  var el=$('claimchip');
  el.innerHTML = S.claimCard
    ? '<span class="chip">认领：'+esc(S.claimCard.name)+'<button type="button" id="claimClear">×</button></span>' : '';
  $('composerText').placeholder = S.claimCard
    ? '关于「'+S.claimCard.name+'」，你想说点什么？（名字自动带上）' : '写点什么，名字自动带上';
  var c=$('claimClear');
  if(c) c.onclick=function(){ S.claimCard=null; renderClaimChip(); };
}
function goClaim(t){ S.claimCard=t; showView('board'); setTimeout(function(){ $('composerText').focus(); },420); }
// 主 composer 的表情选择器：只列「已拥有且贴纸表里有」的 id ——
// S.owned 只是本机缓存，S.STK 才是能拿到图片路径的展示数据，两者缺一就跳过。
function toggleStkPick(){
  var p=$('stkPick'); if(!p) return;
  if(!p.hidden){ p.hidden=true; return; }
  var ids=Object.keys(S.owned||{}).filter(function(id){ return S.STK[id]; });
  if(!ids.length){ setStatus('composerStatus','图鉴还是空的，先去抽一张','err'); return; }
  p.innerHTML=ids.map(function(id){
    return '<img src="'+S.STK[id].file+'" data-stk="'+id+'" title="'+esc(S.STK[id].name||('No.'+id))+'">';
  }).join('');
  Array.prototype.forEach.call(p.querySelectorAll('img'),function(img){
    img.onclick=function(){
      var id=img.getAttribute('data-stk');
      S.msgStk=(S.msgStk===id)?'':id;
      renderStkChip();
    };
  });
  p.hidden=false;
}
function renderStkChip(){
  var p=$('stkPick');
  if(p) Array.prototype.forEach.call(p.querySelectorAll('img'),function(img){
    img.style.outline=(img.getAttribute('data-stk')===S.msgStk)?'2px solid var(--text, #fff)':'';
  });
  var chip=$('stkchip');
  if(chip) chip.innerHTML=S.msgStk
    ?'<span class="chip">表情：'+esc(S.STK[S.msgStk].name||('No.'+S.msgStk))+'<button type="button" id="stkClear">×</button></span>'
    :'';
  var c=$('stkClear'); if(c) c.onclick=function(){ S.msgStk=''; renderStkChip(); };
}
function setStatus(id,msg,kind){
  var el=$(id); el.textContent=msg; el.className='composer-status'+(kind?' '+kind:'');
}
// 发留言：text（≤1000 字）与 sticker 至少有一样；服务端还会再验一次「表情是否在本人图鉴里」，
// card 是认领的角色 id（可为 null）。成功回包带整份 feed，直接替换而不是本地 push。
$('composerSend').onclick=function(){
  var box=$('composerText'), text=box.value.trim();
  setStatus('composerStatus','');
  if(!text && !S.msgStk){ setStatus('composerStatus','写点文字或选张表情再发。','err'); return; }
  var btn=this; btn.disabled=true;
  apiPost('/api/message',{text:text,sticker:S.msgStk,card:S.claimCard?S.claimCard.id:null,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig})
    .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
    .then(function(res){
      btn.disabled=false;
      if(!res.ok){ setStatus('composerStatus',res.d.error||'发送失败','err'); return; }
      box.value=''; S.claimCard=null; renderClaimChip(); S.msgStk=''; renderStkChip();
      S.FEED=res.d.feed||[]; renderFeed();
      setStatus('composerStatus',S.view==='home'?'已送达 · 闲聊会直接出现在下面':'已送达','ok');
      if(S.view==='board') loadBoard();
    })
    .catch(function(){ btn.disabled=false; setStatus('composerStatus','发送失败，稍后再试','err'); });
};
$('composerStk').onclick=toggleStkPick;
function nameHtml(x, cls){
  // 署名：带 pid 的可点开公开档案，匿名/无主的是死文本；荣誉标识（后台授予）包在名字里
  cls = cls || 'msg-by';
  var inner = hname(x.name || '无名氏', x.h);
  if(x.pid) return '<span class="'+cls+' pub" data-pub="'+esc(x.pid)+'">'+inner+'</span>';
  return '<span class="'+cls+'">'+inner+'</span>';
}
function renderFeed(){
  var box=$('homeFeed');
  var head='<div class="feed-head"><span class="tag">随便聊聊 / 没认领任何角色</span>'
    +'<span class="hint">'+S.FEED.length+' 条 · 角色认领在留言板里</span></div>';
  if(!S.FEED.length){ box.innerHTML=head+'<div class="feed-empty">还没有人闲聊，来写第一句吧。</div>'; return; }
  box.innerHTML=head+S.FEED.slice().reverse().map(function(m,i){
    var n=(m.comments||[]).length;
    var likes=m.likes||[], liked=S.PASS&&likes.indexOf(S.PASS.id)>=0;
    // 表情图要放进 feed-text 里：它在外面时会被 flex:1 的文本框挤到整行最右边
    var fimg=(m.sticker&&S.STK[m.sticker])?'<img class="msg-stk sm" src="'+S.STK[m.sticker].file+'" alt="表情">':'';
    return '<div class="feed-item"><span class="msg-no">#'+pad(S.FEED.length-i,3)+'</span>'
      +'<span class="feed-text">'+esc(m.text)+fimg+'</span>'
      +nameHtml(m)
      +'<button class="linkbtn'+(liked?' liked':'')+'" data-like="'+esc(m.id)+'" title="点个赞">'+(liked?'已赞':'赞')+' '+likes.length+'</button>'
      +'<button class="linkbtn" data-open-reply="'+esc(m.id)+'">回复 ('+n+')</button></div>';
  }).join('');
}

/* ---------- quiz ---------- */
function quizResumeLocal(){
  // A-17：答题进度落 localStorage，刷新/误关后续答（重做 15 题没人受得了）
  var saved=null;
  try{ saved=JSON.parse(localStorage.getItem('gq-quiz-progress')||'null'); }catch(e){}
  if(!saved||!saved.answers||!saved.answers.length||saved.idx>=S.QS.length){ return false; }
  S.idx=saved.idx; S.quizAnswers=saved.answers; S.scores=saved.scores||S.scores; S.lastByLane=saved.last||S.lastByLane;
  renderQuestion();
  return true;
}
function quizRestart(){
  S.idx=0; S.results={}; S.quizAnswers=[]; S.TYPES.forEach(function(t){ S.scores[t.id]=0; });
  S.lastByLane={main:null};
  try{ localStorage.removeItem('gq-quiz-progress'); }catch(e){}
  renderQuestion();
}
function quizHome(){
  // I-20：已测且登录 → 直接恢复上次结果卡（首测固化），隐藏「开始」只留重测入口
  // A-19：重测进行中（已答 ≥1 题）不恢复——原 if(!S.idx) 在「点了开始还没答第 1 题」
  // 与「重测到一半切走再回来」都会命中，把进行中的一局静默顶成旧结果卡
  if(S.quizAnswers&&S.quizAnswers.length){ return; }
  // A-18：匿名通行证的结果服务端也落库（app.py 只要求 pass 有效），恢复不该只给
  // 登录态——不然同设备匿名二访被当新面孔从头测，与「结果存在通行证」文案矛盾
  if(S.PASS&&S.PASS.id){
    roomPost('/api/pass/profile',{pass:S.PASS.id,sig:S.PASS.sig},function(err,d){
      if(!err&&d&&d.quizCardId&&byId(d.quizCardId)){ quizRestored(byId(d.quizCardId)); return; }
      quizHomeStart();
    });
    return;
  }
  quizHomeStart();
}
function quizHomeStart(){
  $('quizMain').innerHTML='<div class="section-title">'+S.QS.length+' 道题，凭本能选</div>'
    +'<p class="section-sub">全是群里真发生过的事。凭第一反应选，测完出一张「群友特征卡」——只描述特征，不点真名；想跨设备带着战绩就登录，不登录也能测。</p>'
    +'<div class="rules"><span>不登录也能测</span><span>不点真名</span><span>结果存在通行证</span><span>可以重测</span></div>'
    +'<button class="btn primary big" id="quizStart">开始 →</button>';
  $('quizStart').onclick=function(){
    S.idx=0; S.results={}; S.quizAnswers=[]; S.TYPES.forEach(function(t){ S.scores[t.id]=0; });
    S.lastByLane={main:null}; renderQuestion();
  };
}
function quizRestored(a){
  $('quizMain').innerHTML='<div class="rc-label" style="margin-bottom:16px">你的群友特征卡（上次测的，跨设备跟通行证走）</div>'
    +renderCard(a,'main')
    +'<div class="result-actions"><button class="btn" id="quizRedo">重新测一次 · 新一周的奖励还能领</button>'
    +'<button class="btn" id="triviaGo">彩蛋：群史认证 · '+S.TRIVIA.length+' 题 →</button></div>'
    +'<div id="triviaMount"></div>';
  $('quizRedo').onclick=quizRestart;
  $('triviaGo').onclick=renderTrivia;
  wireCardActions('main', a.id);   // 恢复页同样接上「去角色认领 / 收起」两颗按钮
}
// 每答一题就落一次进度到 gq-quiz-progress（{idx,answers,scores,last}），刷新/误关可续；
// answers 必须答满全部题才在 renderResult 里提交——服务端强校验长度，少一题直接 400。
function renderQuestion(){
  var q=S.QS[S.idx], enteringHook=q.lane==='hook'&&(S.idx===0||S.QS[S.idx-1].lane!=='hook');
  var pct=Math.round(S.idx/S.QS.length*100);
  var html='<div class="q-meta"><span>'+pad(S.idx+1,2)+' / '+S.QS.length+'</span><span>'
    +(q.lane==='hook'?'TIME / WHERE IT GOES':'HOW YOU TALK')+'</span></div>'
    +'<div class="progress"><i style="width:'+pct+'%"></i></div>'
    +'<div class="q-text">'+esc(q.q)+'</div>';
  q.options.forEach(function(o,i){
    html+='<button class="opt" data-i="'+i+'"><span class="opt-key">'+'ABCD'[i]+'</span><span>'+esc(o.text)+'</span><span class="opt-arrow">→</span></button>';
  });
  html+='<div class="q-foot">'+(enteringHook?'后半段换个问法：你的时间都去哪了。这一段不指向任何具体的人。':'选你真会做的那件事，别选你觉得好看的。')+'</div>';
  $('quizMain').innerHTML=html;
  Array.prototype.forEach.call($('quizMain').querySelectorAll('.opt'),function(b){
    b.onclick=function(){
      var pick=parseInt(b.getAttribute('data-i'),10);
      S.quizAnswers.push(pick);
      var dims=q.options[pick].dims;
      dims.forEach(function(d){ S.scores[d]+=1; });
      S.lastByLane[q.lane]=dims[0]; S.idx+=1;
      try{ localStorage.setItem('gq-quiz-progress',JSON.stringify({idx:S.idx,answers:S.quizAnswers,scores:S.scores,last:S.lastByLane})); }catch(e){}
      if(S.idx<S.QS.length) renderQuestion(); else renderResult();
    };
  });
}
// 判型：取该 lane 里得分最高的类型；并列时用「最后一题的主维度」破平（lastByLane），
// 仍并列就按 personalities.json 的顺序取第一个——同分不同卡是正常结果，不是 bug。
function grade(lane){
  var pool=poolOf(lane), best=0, winners=[];
  pool.forEach(function(t){ if(S.scores[t.id]>best) best=S.scores[t.id]; });
  pool.forEach(function(t){ if(S.scores[t.id]===best) winners.push(t.id); });
  var last=S.lastByLane[lane];
  if(winners.length>1&&last&&winners.indexOf(last)>=0) return last;
  return winners[0];
}
// S.HIDDEN（/api/state 下发的 hidden 数组）里的类型不展示原速写，退成 t.fallback 的抽象描述；
// name/subtitle/badge 照常显示，所以「收起」不等于下架。
function renderCard(t,lane){
  var hidden=S.HIDDEN.indexOf(t.id)>=0;
  return '<div class="result-card" style="--accent:'+t.color+'">'
    +'<div class="rc-label">群友特征卡 · 只描述特征，不点真名</div>'
    +'<div class="rc-head"><span class="rc-dot"></span><span class="rc-name">'+esc(t.name)+'</span></div>'
    +'<div class="rc-sub">'+esc(t.subtitle)+'</div>'
    +'<div class="rc-label">群里才看得懂</div>'
    +'<div class="rc-note">'+esc(hidden?t.fallback:t.note)+'</div>'
    +'<div class="rc-badges"><span class="badge">'+esc(t.badge)+'</span><span class="rc-flair">'+esc(t.flair)+'</span></div>'
    +'<div class="rc-claim"><span>'+esc(t.claim)+'</span>'
    +'<button class="btn small" id="claim-'+lane+'">去角色认领 →</button></div>'
    +'<div class="rc-tools"><button class="btn ghost" data-type="'+t.id+'">看这个类型的说明 ?</button>'
    +'<button class="btn ghost" id="hide-'+lane+'">'+(hidden?'已收起这张速写':'收起这张速写')+'</button></div>'
    +'</div>';
}
/* 结果卡的两颗社交按钮接线：renderResult（当场测完）和 quizRestored（老玩家恢复）
   两条路径共用——I-20 改版后恢复页是老玩家默认首屏，只绑一条路径就是死按钮 */
function wireCardActions(lane, id){
  var claim=$('claim-'+lane), hide=$('hide-'+lane);
  if(!claim||!hide||!id) return;
  claim.onclick=function(){ goClaim(byId(id)); };
  hide.onclick=function(){
    var hiding=S.HIDDEN.indexOf(id)<0;
    function doHide(){
      return apiPost('/api/hide',{id:id})
        .then(function(r){ return r.json(); }).then(function(d){ S.HIDDEN=d.hidden||[]; renderResult(true); });
    }
    /* 收起可逆（再点一次就恢复），所以不给 danger 红键；取消是安全出口 */
    if(!hiding){ doHide(); return; }
    confirmAction({ title:'收起这张速写？', danger:false,
      body:'收起后全站都看不到这张速写。再点一次「已收起这张速写」就能恢复，不会丢数据。',
      okText:'收起速写', cancelText:'再想想', failText:'没收起，稍后再试',
      onConfirm:doHide });
  };
}
function renderResult(skipDone){
  try{ localStorage.removeItem('gq-quiz-progress'); }catch(e){}
  S.LANES.forEach(function(lane){ S.results[lane]=grade(lane); });
  var a=byId(S.results.main);
  $('quizMain').innerHTML='<div class="rc-label" style="margin-bottom:16px">测出来了 / 你的群友特征卡</div>'
    +renderCard(a,'main')
    +'<div class="result-actions"><button class="btn primary" id="again">好像不太像我 · 重测</button>'
    +'<button class="btn" id="copyResult">复制结果文案</button>'
    +'<button class="btn" id="triviaGo">彩蛋：群史认证 · '+S.TRIVIA.length+' 题 →</button></div>'
    +'<div id="triviaMount"></div>'
    +'<div class="q-foot">卡只描述特征，不点真名。「收起」只作用于这一张，不需要说明理由。</div>';
  $('again').onclick=quizRestart;   // F-03：quizHome 在已答题时直接 return，绑它等于死按钮
  // 交卷：POST /api/quiz/done {pass,sig,answers} → {ok,gain,pts}。
  // gain=0 属正常（本周已领，或同 IP 本周已领过）；只有真失败才提示重测——没网不补发。
  // skipDone：收起/恢复卡片这类「只是重画页面」的调用不能再交一次卷（P3 双 done 记录）。
  if(!skipDone&&S.PASS&&S.quizAnswers.length===S.QS.length){
    apiPost('/api/quiz/done',{pass:S.PASS.id,sig:S.PASS.sig,answers:S.quizAnswers})
      .then(function(r){ return r.json(); })
      .then(function(d){
        if(d.ok&&d.gain){
          ptsSet(d.pts);
          toastPts(d.gain,'群内小测');
          var foot=$('quizMain').querySelector('.q-foot');
          if(foot) foot.innerHTML='测完 <b class="mono">+'+d.gain+' 分</b>入账，下周再测还有。';
        }
      }).catch(function(){ toastErr('测完了但没提交上（可能没网）：这周的分没到账，重测一次即可'); });
  }
  $('copyResult').onclick=function(){
    var txt='【群内小测】'+a.name+'\n'+a.flair+'\n30 天限定 · 不点真名';
    var btn=this;
    if(navigator.clipboard&&navigator.clipboard.writeText){
      navigator.clipboard.writeText(txt).then(function(){ btn.textContent='已复制 ✓'; },function(){ btn.textContent='复制失败，截图吧'; });
    } else btn.textContent='复制失败，截图吧';
  };
  $('triviaGo').onclick=renderTrivia;
  S.LANES.forEach(function(lane){ wireCardActions(lane, S.results[lane]); });
}

/* ---------- trivia 群史认证 ---------- */
// trScore/trDone 已无人读写（历史残留）；群史认证的计分其实在 renderTrivia 的局部 answered 里。
var trScore=0, trDone=false;
function renderTrivia(){
  var mount=$('triviaMount');
  if(!S.TRIVIA.length){ mount.innerHTML='<div class="hint">群史题加载失败，刷新试试。</div>'; return; }
  var html='<div class="panel" style="margin-top:16px"><div class="section-title">群史认证 · '+S.TRIVIA.length+' 题</div>'
    +'<p class="section-sub">都有正确答案，出处是群里真发生过的场面。答完亮出处，答错也当听个乐。</p>';
  S.TRIVIA.forEach(function(t,ti){
    html+='<div class="tr-block" data-t="'+ti+'"><div class="q-text" style="font-size:15px">'+pad(ti+1,2)+'. '+esc(t.q)+'</div>';
    t.options.forEach(function(o,oi){
      html+='<button class="opt tr-opt" data-ti="'+ti+'" data-oi="'+oi+'"><span class="opt-key">'+'ABCD'[oi]+'</span><span>'+esc(o)+'</span><span class="opt-arrow"></span></button>';
    });
    html+='<div class="tr-note" hidden></div></div>';
  });
  html+='<div class="tr-verdict" id="trVerdict"></div><div class="result-actions">'
    +'<button class="btn ghost" id="trReset">再考一次</button>'
    +'<button class="btn" id="trBack">回到结果 →</button></div></div>';
  mount.innerHTML=html;
  var answered={};
  mount.querySelectorAll('.tr-opt').forEach(function(b){
    b.onclick=function(){
      var ti=parseInt(b.getAttribute('data-ti'),10), oi=parseInt(b.getAttribute('data-oi'),10);
      if(answered[ti]!==undefined) return;
      answered[ti]=oi;
      var t=S.TRIVIA[ti], block=mount.querySelector('[data-t="'+ti+'"]');
      block.querySelectorAll('.tr-opt').forEach(function(bb,j){
        if(j===t.answer) bb.classList.add('tr-good');
        else if(j===oi) bb.classList.add('tr-bad');
        bb.disabled=true;
      });
      var note=block.querySelector('.tr-note');
      note.hidden=false;
      note.innerHTML='<b>'+(oi===t.answer?'答对了 ✓':'答错了，正确答案是 '+'ABCD'[t.answer])+'</b> · '+esc(t.note);
      var total=Object.keys(answered).length, right=0;
      Object.keys(answered).forEach(function(k){ if(answered[k]===S.TRIVIA[k].answer) right+=1; });
      var v=$('trVerdict');
      if(total===S.TRIVIA.length){
        v.innerHTML='<div class="rc-label" style="margin-bottom:8px">认证结果</div>'
          +'<div class="tr-title">'+trTitle(right)+'（答对 '+right+' / '+S.TRIVIA.length+'）</div>'
          +'<div class="q-foot">结果只是好玩，答错说明你潜水有功。</div>';
      }
    };
  });
  $('trReset').onclick=renderTrivia;
  $('trBack').onclick=function(){ mount.innerHTML=''; };
}
function trTitle(n){
  var r = S.TRIVIA.length ? n / S.TRIVIA.length : 0;
  if(r <= 0) return '刚进群的样子';
  if(r < 0.4) return '潜水员，登记在册';
  if(r < 0.7) return '老群友，实锤';
  if(r < 0.9) return '群史课代表';
  return '考古学家本人';
}

/* ---------- board ---------- */
// 留言板的唯一数据源是 S.MESSAGES（服务端整份下发）；发/改/删/赞/回复也都用回包整体替换，
// 前端不做局部增删——这样排序、编号、计数永远和服务端一致。
function loadBoard(){
  fetch('/api/board').then(function(r){ return r.json(); }).then(function(d){
    S.MESSAGES=d.messages||[]; renderBoard();
  }).catch(function(){ $('boardList').innerHTML='<div class="err">留言加载失败，点刷新再试。</div>'; });
}
// 拼串纪律：服务端文本（m.text/name/评论正文）一律 esc；id 进 data-* 也要 esc；
// 只有静态配置里的字段（stickers.json 的 .file、personalities.json 的 .color）直接拼。
// 编辑/删除按钮只按「pid 是否等于本人通行证」显影，纯 UI 提示——归属校验在服务端。
function msgCardHtml(m){
  var t=m.card?byId(m.card):null, num=S.MESSAGES.indexOf(m)+1;
  var mine=S.PASS&&m.pid&&m.pid===S.PASS.id;
  var tag=t?'<button class="mtag" data-type="'+t.id+'" style="--tag:'+t.color+'">'+esc(t.name)+' ?</button>':'';
  var cs=m.comments||[], open=!!S.openReplies[m.id];
  var replies=open?'<div class="replies">'
    +(cs.length?cs.map(function(c,j){
        var cmine=S.PASS&&c.pid&&c.pid===S.PASS.id;
        var cimg=(c.sticker&&S.STK[c.sticker])?'<img class="msg-stk sm" src="'+S.STK[c.sticker].file+'" alt="表情">':'';
        var cbody=(S.editingCmt===c.id)
          ?'<input class="reply-input" id="ce-'+esc(c.id)+'" maxlength="140" value="'+esc(c.text)+'">'
           +'<button class="btn small" data-save-cmt="'+esc(c.id)+'">存</button>'
           +'<button class="linkbtn" data-cancel-edit="1">取消</button>'
          :'<span>'+esc(c.text)+cimg+(c.edited?'<span class="hint">（已编辑）</span>':'')+'</span>'
           +(cmine?'<button class="linkbtn" data-edit-cmt="'+esc(c.id)+'">改</button>'
                  +'<button class="linkbtn" data-del-cmt="'+esc(c.id)+'">删</button>':'');
        return '<div class="reply"><span class="reply-no">'+pad(j+1,2)+'</span>'+cbody+nameHtml(c)+'</div>';
      }).join(''):'<div class="hint">还没有回复</div>')
    +'<div class="reply-row"><input class="reply-input" id="ri-'+esc(m.id)+'" maxlength="140" placeholder="回一句，名字自动带上"><button class="btn small" data-rstk="'+esc(m.id)+'" type="button">'+(S.replyStk[m.id]?'表情 ✓':'表情')+'</button><button class="btn small" data-send-reply="'+esc(m.id)+'">回复</button></div>'
    +'<div class="stk-pick" id="rsp-'+esc(m.id)+'" hidden></div>'
    +'<div class="reply-err" id="re-'+esc(m.id)+'"></div></div>':'';
  var mstk=(m.sticker&&S.STK[m.sticker])?'<img class="msg-stk" src="'+S.STK[m.sticker].file+'" alt="表情">':'';
  var mbody=(S.editingMsg===m.id)
    ?'<div class="msg-text"><textarea class="reply-input" id="me-'+esc(m.id)+'" maxlength="1000" rows="3">'+esc(m.text)+'</textarea>'
     +'<button class="btn small" data-save-msg="'+esc(m.id)+'">保存</button>'
     +'<button class="linkbtn" data-cancel-edit="1">取消</button></div>'
    :'<div class="msg-text">'+esc(m.text)+(m.edited?'<span class="hint">（已编辑）</span>':'')+mstk+'</div>';
  var likes=m.likes||[], liked=S.PASS&&likes.indexOf(S.PASS.id)>=0;
  var acts='<div class="msg-actions"><button class="linkbtn" data-reply="'+esc(m.id)+'">'+(open?'收起回复':'回复 ('+cs.length+')')+'</button>'
    +'<button class="linkbtn'+(liked?' liked':'')+'" data-like="'+esc(m.id)+'">'+(liked?'已赞':'赞')+' '+likes.length+'</button>'
    +(mine?'<button class="linkbtn" data-edit-msg="'+esc(m.id)+'">编辑</button>'
          +'<button class="linkbtn" data-del-msg="'+esc(m.id)+'">删除</button>':'')
    +'</div>';
  return '<div class="msg-card"><div class="msg-top"><span class="msg-no">#'+pad(num,3)+'</span>'+tag+nameHtml(m)+'</div>'
    +mbody+acts+replies+'</div>';
}
function renderBoard(){
  // 未知卡 id 的留言降级进闲聊区，绝不让角色认领分组崩掉（历史脏数据防御）
  var claimed=S.MESSAGES.filter(function(m){ return m.card && byId(m.card); });
  var casual=S.MESSAGES.filter(function(m){ return !claimed.includes(m); });
  var groups={};
  claimed.forEach(function(m){ (groups[m.card]=groups[m.card]||[]).push(m); });
  var order=Object.keys(groups).sort(function(a,b){
    return S.TYPES.findIndex(function(t){return t.id===a;})-S.TYPES.findIndex(function(t){return t.id===b;});
  });
  var html='<div class="board-section"><div class="section-title">角色认领</div>'
    +'<span class="hint">这些留言认领了某个类型 · 点类型名看说明</span>'
    +(order.length?order.map(function(cid){
      var t=byId(cid);
      return '<div class="board-group"><div class="group-head">'
        +'<button class="mtag" data-type="'+cid+'" style="--tag:'+t.color+'">'+esc(t.name)+' ?</button>'
        +'<span class="hint">'+groups[cid].length+' 条</span></div>'
        +groups[cid].slice().reverse().map(msgCardHtml).join('')+'</div>';  // 新留言在上面
    }).join(''):'<div class="empty">还没有人认领任何角色。</div>')+'</div>';
  html+='<div class="board-section"><div class="section-title">随便聊聊</div>'
    +'<span class="hint">没认领角色的留言 · 首页也能看到这些</span>'
    +(casual.length?casual.slice().reverse().map(msgCardHtml).join(''):'<div class="empty">还没有闲聊。</div>')+'</div>';
  $('boardList').innerHTML=html;
}
function replyStkToggle(mid){
  // 回复框自己的表情选择器：和主 composer 的 stkPick 同款交互
  var p=$('rsp-'+mid); if(!p) return;
  if(!p.hidden){ p.hidden=true; return; }
  var ids=Object.keys(S.owned||{}).filter(function(id){ return S.STK[id]; });
  if(!ids.length){ setStatus('composerStatus','图鉴还是空的，先去抽一张','err'); return; }
  p.innerHTML=ids.map(function(id){
    return '<img src="'+S.STK[id].file+'" data-rstk-pick="'+id+'" data-mid="'+mid+'" title="'+esc(S.STK[id].name||('No.'+id))+'">';
  }).join('');
  p.hidden=false;
  replyStkPaint(mid);
}
function replyStkPaint(mid){
  var p=$('rsp-'+mid); if(!p) return;
  Array.prototype.forEach.call(p.querySelectorAll('img'),function(img){
    img.style.outline=(S.replyStk[mid]===img.getAttribute('data-rstk-pick'))?'2px solid var(--text, #fff)':'';
  });
  var b=document.querySelector('[data-rstk="'+mid+'"]');
  if(b) b.textContent=S.replyStk[mid]?'表情 ✓':'表情';
}
function submitReply(id){
  var input=$('ri-'+id), err=$('re-'+id), text=input?input.value.trim():'';
  if(err) err.textContent='';
  if(!text && !S.replyStk[id]){ if(err) err.textContent='写点文字或选张表情再发。'; return; }
  apiPost('/api/comment',{id:id,text:text,sticker:S.replyStk[id]||'',pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig})
    .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
    .then(function(res){
      if(!res.ok){ if(err) err.textContent=res.d.error||'发送失败'; return; }
      S.replyStk[id]='';
      S.MESSAGES=res.d.messages||[]; S.openReplies[id]=true; renderBoard();
      S.FEED=S.MESSAGES.filter(function(m){ return !m.card; });
    });
}
function boardPost(path,body){
  // 留言/评论的编辑与删除共用：成功后统一用服务端返回刷整面墙
  return apiPost(path,body)
    .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
    .then(function(res){
      if(!res.ok){ setStatus('composerStatus',res.d.error||'操作失败','err'); return false; }
      S.editingMsg=null; S.editingCmt=null;
      S.MESSAGES=res.d.messages||[]; renderBoard();
      S.FEED=S.MESSAGES.filter(function(m){ return !m.card; }); renderFeed();
      return true;
    });
}
function msgEdit(id,text){ boardPost('/api/message/edit',{id:id,text:text,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig}); }
/* 2026-11-15：原生 confirm 换成站内 Dialog（DESIGN §7）——写清对象与后果、红键、
   默认焦点在「取消」、提交中防重复；删除不可恢复，不给「撤销」。 */
function msgDel(id){
  return confirmAction({
    title:'删除这条留言？', danger:true,
    body:'这条留言和它下面的回复会一起删掉。删了不能恢复。',
    okText:'永久删除', failText:'没删掉，稍后再试',
    onConfirm:function(){
      return boardPost('/api/message/del',{id:id,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig})
        .then(function(ok){ if(!ok) throw new Error('没删掉，稍后再试'); });
    }
  });
}
function likePost(id){
  // 一人一赞可取消；匿名没有通行证身份，服务端会拒，前端提前拦给个提示
  if(!S.PASS||!S.PASS.id){ setStatus('composerStatus','登录通行证才能点赞','err'); return; }
  apiPost('/api/message/like',{id:id,pass:S.PASS.id,sig:S.PASS.sig})
    .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
    .then(function(res){
      if(!res.ok){ setStatus('composerStatus',res.d.error||'点赞失败','err'); return; }
      S.MESSAGES=res.d.messages||[]; renderBoard();
      S.FEED=S.MESSAGES.filter(function(m){ return !m.card; }); renderFeed();
    });
}
function cmtEdit(id,text){ boardPost('/api/comment/edit',{id:id,text:text,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig}); }
function cmtDel(id){
  return confirmAction({
    title:'删除这条回复？', danger:true,
    body:'这条回复会从留言下面移除。删了不能恢复。',
    okText:'永久删除', failText:'没删掉，稍后再试',
    onConfirm:function(){
      return boardPost('/api/comment/del',{id:id,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig})
        .then(function(ok){ if(!ok) throw new Error('没删掉，稍后再试'); });
    }
  });
}
/* 成就展示：铭牌（稀有成就）→ 牌桌（dz_/mj_/liar_）→ 其它。铭牌 id 必须与
   服务端 gq/points.py::NAMEPLATE_IDS、js/achfx.js 的 NP 三处一致；
   2026-11-13 追加 gkai_d5_white（执白掀翻必胜级 AI，五子棋侧首枚金铭牌）；
   2026-11-15 追加 rg_hand1e14（肉鸽单手 100 万亿，肉鸽侧首枚金铭牌）。 */
var NP_ACH=['mj_chinitsu','mj_kokushi','mj_kokushi13','mj_chuuren','mj_chinroto','mj_ryuisou',
  'mj_tsuisou','mj_daisangen','mj_suuankou','mj_suuankou_tanki','mj_tenhou','mj_chiihou',
  'gkai_d5_white','rg_hand1e14'];
function achTileHtml(a,cls,wear,wn){
  /* wear=个人资料页才给佩戴按钮（群友档案只读）；wn=这张正戴着 */
  var btn=(wear&&a.unlocked)?('<button class="ach-wear'+(wn?' on':'')+'" data-wear="'+esc(a.id)+'" '
    +'aria-label="'+(wn?'摘下':'戴上')+' '+esc(a.name)+'">'+(wn?'佩戴中':'戴上')+'</button>'):'';
  return '<div class="ach-tile'+(cls?' '+cls:'')+(a.unlocked?' on':'')+(wn?' worn':'')
    +'" title="'+esc(a.desc)+'"><b>'+esc(a.name)+'</b><span>'+esc(a.desc)+'</span>'+btn+'</div>';
}
/* I-12 佩戴：铭牌（NP_ACH）进 nameplate 槽，其它已解锁成就进 badge 槽，再点一次摘下。
   合法性（必须已解锁、铭牌不能戴进普通槽）全在服务端 points.set_appearance 判，前端只管发。 */
function wearAch(id,on){
  if(!S.PASS||!S.PASS.id){ toastErr('先登录或领个通行证再戴成就'); return; }
  var slot=(NP_ACH.indexOf(id)>=0)?'nameplate':'badge';
  roomPost('/api/pass/appearance',{pass:S.PASS.id,sig:S.PASS.sig,slot:slot,value:on?id:null},function(err,d){
    if(err){ toastErr(err); return; }
    S.MY_COSMETICS=d.cosmetics||{};
    toastOk(on?'戴上了 ✓':'摘下了');
    if(S.view==='profile') renderProfile();
    if($('myCard')) renderMyCard();
  });
}
function achSectionHtml(achs,showAll,worn){
  /* showAll=true 个人资料（含未解锁的当目标）；false 群友档案（只回已解锁，空组不画）
     worn = {nameplate, badge}：只个人资料传，群友档案不给佩戴入口 */
  var all=achs||[];
  var isWorn=function(a){ return !!worn&&(worn.nameplate===a.id||worn.badge===a.id); };
  var np=all.filter(function(a){ return NP_ACH.indexOf(a.id)>=0; });
  var isTable=function(a){ return /^(dz_|mj_|liar_)/.test(a.id)&&NP_ACH.indexOf(a.id)<0; };
  var t=all.filter(isTable), o=all.filter(function(a){ return !isTable(a)&&NP_ACH.indexOf(a.id)<0; });
  if(!showAll){
    var only=function(l){ return l.filter(function(a){ return a.unlocked; }); };
    np=only(np); t=only(t); o=only(o);
  }
  var block=function(label,l,first,cls){
    if(!l.length) return '';
    var head=label+(showAll?'　'+l.filter(function(a){ return a.unlocked; }).length+' / '+l.length:'');
    return '<div class="rc-label" style="margin:'+(first?'0':'16')+'px 0 8px">'+head+'</div>'
      +'<div class="ach-grid">'+l.map(function(a){ return achTileHtml(a,cls,!!worn,isWorn(a)); }).join('')+'</div>';
  };
  return block('铭牌 · 稀有成就',np,true,'np')+block('牌桌 · 斗地主 / 麻将 / 骗子酒馆',t,!np.length)+block('其它成就',o,false);
}
/* 手速纪录口径标记（2026-11-07）：rt=本地反应时（不含网络），arrival=到包值（含网络）。
   服务端对缺 *_cal 的老纪录按 arrival 下发，所以这里只认 rt 与否即可。 */
function duelCalTag(cal){ return cal==='rt' ? '本地计时' : '含网络延迟'; }
/* 战绩格：个人资料与群友档案共用（I-28：短内容一行一条占满整行，右侧大片死白）。
   字段口径不变：ddz=dz_w 地主胜 / dz_f 农民胜 / dz_spring 春天；mj=mj_1..mj_4 各顺位次数。
   容器要带 .d-list.stats，样式在 index.html。 */
function statRowsHtml(st){
  var dzW=st.dz_w||0, dzF=st.dz_f||0, dzS=st.dz_spring||0;
  var m=[st.mj_1||0,st.mj_2||0,st.mj_3||0,st.mj_4||0], mjN=m[0]+m[1]+m[2]+m[3];
  var mines=st.mines_n?('胜率 '+Math.round((st.mines_w||0)*100/st.mines_n)+'%（'
      +(st.mines_w||0)+'/'+st.mines_n+'）'):'还没排过';
  function c(k,v,wide){ return '<div class="d-item'+(wide?' wide':'')+'"><b>'+k+'</b><span>'+v+'</span></div>'; }
  return [
    c('五子棋','胜 '+(st.gk_w||0)+' · 负 '+(st.gk_l||0)+' · 平 '+(st.gk_d||0)),
    c('手速对决',st.duel_best?('最快 '+st.duel_best+' ms（'+duelCalTag(st.duel_best_cal)+'）'
      +(st.duel_best_cal!=='rt'&&st.duel_best_rt!=null?(' · 本地计时最快 '+st.duel_best_rt+' ms'):'')):'还没跑过'),
    c('反应测试',st.rx_best?('最快 '+st.rx_best+' ms'):'还没测过'),
    c('谁是卧底','赢 '+(st.sp_w||0)+' / 玩 '+(st.sp_n||0)+' 局'),
    c('你画我猜','猜中 '+(st.dw_g||0)+' 次 · 画被猜中 '+(st.dw_p||0)+' 次',1),
    c('数字翻牌记忆',st.chimp_best!=null?('最高 '+st.chimp_best+' 个'):'还没玩过'),
    c('验证码记忆',st.num_best!=null?('最高 '+st.num_best+' 位'):'还没玩过'),
    c('顺序记忆',st.seq_best!=null?('最高 '+st.seq_best+' 步'):'还没玩过'),
    c('扫雷','初 '+(st.mines_best_beg!=null?st.mines_best_beg+'s':'—')
      +' · 中 '+(st.mines_best_inter!=null?st.mines_best_inter+'s':'—')
      +' · 高 '+(st.mines_best_exp!=null?st.mines_best_exp+'s':'—')+' · '+mines,1),
    c('肉鸽牌局',st.rogue_best_depth
      ?('最深抵达第 '+st.rogue_best_depth+' 层'):'还没开过局',1),
    c('斗地主',(dzW+dzF)
      ?('地主胜 '+dzW+' · 农民胜 '+dzF+' · 春天 '+dzS):'还没上过牌桌',1),
    c('璃魂麻将',mjN
      ?('头名 '+m[0]+' · 2 位 '+m[1]+' · 3 位 '+m[2]+' · 4 位 '+m[3]+'（共 '+mjN+' 场半庄）'):'还没打过半庄',1),
    c('骗子酒馆','存活到最后 '+(st.liar_w||0)+' / '+(st.liar_n||0)+' 局 · 识破谎言 '+(st.liar_caught||0)+' 次',1)
  ].join('');
}
// 他人档案走 /api/pass/pub：只回展示字段，不含 pass/sig；404 = 查无此人，静默不弹窗。
function showPub(pid){
  apiPost('/api/pass/pub',{pid:pid})
    .then(function(r){ return r.json(); }).then(function(d){
      if(d.error) return;
      var st=d.st||{}, unl=d.ach.filter(function(a){ return a.unlocked; });
      $('pubModal').innerHTML='<div class="tm-card">'
        +'<button class="tm-close" id="pubClose">×</button>'
        +'<div class="rc-label">群友档案</div>'
        +'<div class="tm-title" style="margin:4px 0 2px"><span class="rc-dot"></span>'+hname(d.name,d.honor)+'</div>'
        +(function(){  // I-31③：戴了铭牌就把「本尊的名片」摊开给人看；未佩戴什么都不显示（匿名通行证也没档案可看）
          var np=d.cosmetics&&d.cosmetics.nameplate; if(!np) return '';
          var m=(d.ach||[]).filter(function(a){ return a.id===np; })[0];
          return '<div class="tm-plaque">铭牌 · '+esc(m?m.name:np)+'</div>';
        })()
        +'<div class="tm-sub">积分 '+fmt(d.pts)+' · 图鉴 '+d.owned+'/'+d.total+(d.quizCard?' · 称号「'+esc(d.quizCard)+'」':'')+'</div>'
        +'<div class="rchips" style="margin:12px 0 6px">'
        +'<span class="rchip">五子棋段位 · '+esc(d.tiers.gomoku)+'</span>'
        +'<span class="rchip">手速段位 · '+esc(d.tiers.duel)+'</span>'
        +'<span class="rchip">卧底段位 · '+esc(d.tiers.spy)+'</span>'
        +'<span class="rchip">画猜段位 · '+esc(d.tiers.draw)+'</span>'
        +'<span class="rchip">反应段位 · '+esc(d.tiers.rx)+'</span>'
        +'<span class="rchip">翻牌段位 · '+esc(d.tiers.chimp)+'</span>'
        +'<span class="rchip">验证码段位 · '+esc(d.tiers.num)+'</span>'
        +'<span class="rchip">顺序段位 · '+esc(d.tiers.seq)+'</span>'
        +'<span class="rchip">扫雷段位 · '+esc(d.tiers.mines)+'</span>'
        +'<span class="rchip">斗地主段位 · '+esc(d.tiers.ddz)+'</span>'
        +'<span class="rchip">璃魂麻将段位 · '+esc(d.tiers.mj)+'</span>'
        +(d.rx_best?'<span class="rchip">反应最快 · '+d.rx_best+' ms</span>':'')
        +'</div>'
        +'<div class="d-list stats" style="margin:10px 0">'
        +statRowsHtml(st)
        +'</div>'
        /* pub 只回已解锁成就，写「N / N」是误导，改成不带分母 */
        +'<div class="rc-label">已解锁成就 '+unl.length+' 项</div>'
        +(unl.length?achSectionHtml(d.ach,false):'<div class="hint">还没解锁任何成就。</div>')
        +'</div>';
      $('pubModal').hidden=false;
      var c=$('pubClose'); if(c) c.onclick=function(){ $('pubModal').hidden=true; };
    }).catch(function(){});
}
$('boardRefresh').onclick=loadBoard;

/* ---------- gacha ---------- */
/* GPOOL/POOLS（抽卡池状态）与 ROOMS（大厅房间）在 store.js */
// 卡池数据来自 /api/gacha/pools（概率与成员在 data/gacha.json，服务端才是权威）；
// 这里只用 rates.SSR 算展示用的百分比，字段缺失按 5% 兜底。
function setPool(p){
  S.GPOOL=p;
  if(!S.POOLS) return;
  var box=$('poolChips'), hint='', prev='';
  box.innerHTML=S.POOLS.pools.map(function(x){
    return '<button class="btn small'+(x.name===p?' primary':'')+'" data-pool="'+esc(x.name)+'">'+esc(x.label)+'</button>';
  }).join('');
  Array.prototype.forEach.call(box.querySelectorAll('[data-pool]'),function(b){
    b.onclick=function(){ setPool(b.getAttribute('data-pool')); };
  });
  var cur=S.POOLS.pools.filter(function(x){ return x.name===p; })[0]||{};
  if(cur.ssr){
    hint='SSR 必出本弹 '+cur.ssr.length+' 张（概率 '+Math.round((cur.rates&&cur.rates.SSR||0.05)*100)+'%）';
    prev='<div class="gten gten-prev" style="margin-top:10px">'+cur.ssr.map(function(id){
      return S.STK[id]?stickerHtml(S.STK[id],true):'';
    }).join('')+'</div>';
  } else {
    hint='全图鉴 '+S.STICKERS.length+' 张按稀有度抽（SSR '+Math.round((cur.rates&&cur.rates.SSR||0.05)*100)+'%）';
    /* 视觉 v3：默认池原先 prev=''，整页一张图都没有。补 4 张真实 SSR 卡面做预览，
       与 UP 池共用 .gten-prev 的密集排版，不新增资源、不改接口。 */
    var picks=(S.STICKERS||[]).filter(function(x){ return x.rarity==='SSR'; }).slice(0,4);
    if(picks.length) prev='<div class="gten gten-prev" style="margin-top:10px">'
      +picks.map(function(x){ return stickerHtml(x,true); }).join('')+'</div>';
  }
  /* I-06：poolHint 元素已不在标记里（并行批次遗留），判空防炸整条 boot 链。
     视觉 v3 顺手把算出来的 hint 显示在预览条上方，不再白算一遍。 */
  var ph=$('poolHint'); if(ph) ph.textContent=hint;
  $('poolPreview').innerHTML=(hint?'<div class="hint" style="margin:10px 0 2px">'+esc(hint)+'</div>':'')+prev;
}
function loadPools(){
  fetch('/api/gacha/pools').then(function(r){ return r.json(); }).then(function(d){
    S.POOLS=d; setPool(d.default||S.GPOOL); renderDex();
  }).catch(function(){});
}
// gq-owned 是「本机图鉴」缓存，只为离线也能把图鉴格画满；
// 服务端始终以 rec.owned 为准校验并下发——手改这个键只会让本地显示错，用不了没拥有的表情（403）。
function loadOwned(){
  try{ S.owned=JSON.parse(localStorage.getItem('gq-owned')||'{}')||{}; }catch(e){ S.owned={}; }
}
function saveOwned(){ try{ localStorage.setItem('gq-owned',JSON.stringify(S.owned)); }catch(e){} }
var DRWBUSY=false;
/* 抽卡上锁/解锁：一次请求期间锁住两个按钮，请求结束（成功/业务失败/网络异常）必须解锁。
   旧写法只在开始置 true、没有任何地方复位，抽过一次就再也点不动（只能刷新页面）。 */
function drawBusy(on){
  DRWBUSY=on;
  var b1=$('draw1'), b2=$('draw10');
  if(b1) b1.disabled=on;
  if(b2) b2.disabled=on;
}
function doDraw(n){
  if(!S.PASS){ $('drawResult').innerHTML='<div class="err">通行证还没就绪，刷新一下再抽。</div>'; return; }
  if(DRWBUSY) return;   // in-flight 防抖：连点会并发扣分、响应乱序互相覆盖
  drawBusy(true);
  $('drawResult').innerHTML='<div class="empty">卡池转着呢…</div>';
  // 抽卡经济全在服务端：价格、概率、十连保底 SR、200 抽 SSR 天井都在 /api/gacha/draw 里算；
  // 前端只渲染返回的 cards，重复卡按稀有度返还（refund 合计回显），owned 会被服务端整份覆盖。
  apiPost('/api/gacha/draw',{pass:S.PASS.id,sig:S.PASS.sig,n:n,pool:S.GPOOL})
    .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
    .then(function(res){
      if(!res.ok){ $('drawResult').innerHTML='<div class="err">'+esc(res.d.error||'抽卡失败')+'</div>'; return; }
      ptsSet(res.d.pts);
      S.owned={}; res.d.owned.forEach(function(id){ S.owned[id]=1; }); saveOwned();
      var dupes=res.d.cards.filter(function(c){ return c.dupe; });
      var refund=dupes.reduce(function(a,c){ return a+c.refund; },0);
      var arr=res.d.cards.map(function(c){ return S.STK[c.id]; }).filter(Boolean);
      $('drawResult').innerHTML=(refund?'<div class="bulk-note">重复 x'+dupes.length+'，按稀有度返还 '+refund+' 分。</div>':'')
        +bulkNote(arr)+(n===1
          ? '<div class="gsingle">'+stickerHtml(arr[0])+'</div>'
          : '<div class="gten">'+arr.map(function(s){ return stickerHtml(s,true); }).join('')+'</div>');
      renderDex();
    })
    .catch(function(){ $('drawResult').innerHTML='<div class="err">连不上了，稍后再试</div>'; })
    // 链尾统一解锁：成功、业务失败、异常都会走到这里。
    // 用 then 的两个回调而不是 finally，避免依赖 ES2018（也兼容老 WebView）
    .then(function(){ drawBusy(false); }, function(){ drawBusy(false); });
}
/* 小丑牌效果行（2026-11-15 用户拍板）：卡池预览 / 抽卡结果 / 图鉴收藏，每个表情包
   下面都标出它在肉鸽牌局里当小丑牌的效果。映射来自 /api/gacha/pools 的 joker_fx
   （服务端每次现读 data/rogue_jokers.json，另一个并行批次加卡后刷新即生效，不靠前端
   缓存）；未映射的贴纸显示「下版本更新」。文案 = 梗名 · 效果一句话，CSS 两行截断，
   点效果行原地展开/收起（见 document click 里的 .gfx[data-gfx] 分支）。 */
function fxOf(id){
  var fx=S.POOLS&&S.POOLS.joker_fx;
  return (fx&&fx[id])||null;
}
function fxHtml(s,extra){
  var fx=fxOf(s.id), cls='gfx'+(extra?' '+extra:'');
  if(!fx) return '<span class="'+cls+' gfx-none">效果：下版本更新</span>';
  var tier=String(fx.tier||'').toLowerCase().replace(/[^a-z]/g,'');
  if(tier) cls+=' gfx-t-'+tier;
  return '<span class="'+cls+'" data-gfx="1" title="'
    +esc((fx.name||'小丑牌')+' · '+(fx.desc||''))+'">'
    +'<b class="gfx-name">'+esc(fx.name||'小丑牌')+'</b>'
    +'<span class="gfx-desc"> · '+esc(fx.desc||'')+'</span></span>';
}
function stickerHtml(s,small){
  var t=byId(s.type);
  return '<div class="gcard rar-'+s.rarity+(small?' small':'')+'">'
    +'<div class="gmedia"><img src="'+s.file+'" alt="表情包 '+s.id+'" loading="lazy"></div>'
    +'<div class="gmeta"><span class="grar">'+s.rarity+'</span><span class="gno">No.'+s.id+'</span>'
    +(s.animated?'<span class="ganim">动图</span>':'')+'</div>'
    +'<div class="glabel">'+esc(s.label)+'</div>'
    +'<div class="galias-row"><span class="galias">群里叫「'+esc(s.alias)+'」</span>'
    +(s.series?'<span class="gseries '+(s.series==='cry'?'cry':'')+'">同模板 · '+(s.series==='cry'?'4':'8')+' 版</span>':'')
    +'</div>'
    +'<div class="gscene">'+esc(s.scene)+'</div>'
    +fxHtml(s)
    +(t?'<button class="mtag" data-type="'+t.id+'" style="--tag:'+t.color+'">'+esc(t.name)+' ?</button>':'')
    +'</div>';
}
function showSticker(id){
  var s=S.STICKERS.filter(function(x){ return x.id===id; })[0];
  if(!s) return;
  $('drawResult').innerHTML='<div class="gsingle">'+stickerHtml(s)+'</div>';
  // 换装入口（I-02/I-04 批次 C）：已拥有的贴纸可设为头像/摘下
  if(S.PASS&&S.PASS.id&&S.owned[id]){
    var isAv=S.MY_COSMETICS&&S.MY_COSMETICS.avatar===id;
    var bar=document.createElement('div');
    bar.style.cssText='display:flex;gap:8px;justify-content:center;margin:8px 0 4px';
    bar.innerHTML='<button class="btn small" id="avToggle">'+(isAv?'摘下头像':'设为头像')+'</button>'
      +'<span class="hint" style="align-self:center">'+(isAv?'当前头像就是它':'头像会在首页小档案和完整档案显示')+'</span>';
    $('drawResult').appendChild(bar);
    $('avToggle').onclick=function(){
      roomPost('/api/pass/appearance',{pass:S.PASS.id,sig:S.PASS.sig,slot:'avatar',value:isAv?null:id},function(err,d){
        if(err){ toastErr(err); return; }
        S.MY_COSMETICS=d.cosmetics||{};
        toastOk(isAv?'头像摘下了':'头像换好了 ✓');
        showSticker(id);   // 重画按钮态
        if($('myCard')) renderMyCard();
        if(S.view==='profile') renderProfile();
      });
    };
  }
  window.scrollTo({top:0,behavior:'smooth'});
}
function bulkNote(arr){
  var out=[];
  ['smug','cry'].forEach(function(k){
    var c=arr.filter(function(s){ return s.series===k; }).length;
    if(c>=3) out.push(c+' 张「'+(k==='smug'?'同一个笑':'同款泪眼')+'」');
  });
  return out.length
    ? '<div class="bulk-note">量产确认 ✓ 本次抽到 '+out.join(' / ')+'。模板没换，只换了群友的 OC。</div>'
    : '';
}
function renderDex(){
  $('dexCount').textContent=Object.keys(S.owned).length+' / '+S.STICKERS.length;
  $('dexGrid').innerHTML=S.STICKERS.map(function(s){
    return S.owned[s.id]
      /* 已拥有格 = 方形卡面 + 效果行（2026-11-15）：dexpic 包住图片与稀有度角标，
         下方 .gfx 与卡池/抽卡结果同一套文案规则；data-sticker 仍在整格上，
         点图面照旧打开详情，点效果行只展开/收起（见 document click）。 */
      ? '<button class="dex-cell got" data-sticker="'+s.id+'" title="No.'+s.id+' · '+s.rarity+' · '+esc(s.label)+'（群里叫「'+esc(s.alias)+'」）">'
        +'<span class="dexpic"><img src="'+s.file+'" loading="lazy"><span class="dex-rar">'+s.rarity+'</span></span>'
        +fxHtml(s,'gfx-dex')+'</button>'
      : '<div class="dex-cell"><span class="dex-no">'+s.id+'</span></div>';
  }).join('');
}
$('draw1').onclick=function(){ doDraw(1); };
$('draw10').onclick=function(){ doDraw(10); };
loadPools();

/* ---------- P2 单人游戏：记忆三件 + 扫雷（soloPost 已迁 js/solo.js） ---------- */
function soloAbandon(prev){
  // 中途离开：主动让服务端收工结算（没扣完的命也按已过关数给分），一次性
  if(prev==='chimp'&&CH.tok){ soloPost('/api/chimp/end',{token:CH.tok},function(){}); CH.tok=null; }
  if(prev==='num'&&NM.tok){ soloPost('/api/num/end',{token:NM.tok},function(){}); NM.tok=null; }
  if(prev==='seq'){ seqStop(); if(SQ.tok){ soloPost('/api/seq/end',{token:SQ.tok},function(){}); SQ.tok=null; } }
  if(prev==='mines') MN.tok=null;   // 扫雷没通关没踩雷没有结算点，让服务端 TTL 自清
}
/* ---- chimp ---- */
// 单人三件（chimp/num/seq）共用的约定：
// ① 出题判卷全在服务端，本地只持有 token、当前关数和已点击数；
// ② 离开视图必须调 /api/{g}/end 收工结算（见 soloAbandon），否则这局的分不入账；
// ③ 交卷太快（< 0.25 秒/关 × 关数，chimp 0.15）会被 400 拒且不扣命——别当成 bug。
// CH = 数字翻牌记忆的当前局：tok=服务端局凭证；level=本关数字个数；lives=剩余命；
// next=下一个该点的数字；clicks=已按下的格子（就是交卷答案）；cells=服务端给的 {格号:数字}；
// busy=交卷/过场期间锁点击（防连点重复交卷）。
var CH={tok:null,level:0,lives:3,next:1,clicks:[],cells:{},busy:false};
/* 棋盘限宽后按实际格宽算数字字号：约 50%，PC 不被 160px 大格稀释，手机也不挤 */
function chimpFit(){
  var g=$('chimpGrid'); if(!g) return;
  var cols=+(g.getAttribute('data-cols')||7);
  var gap=parseFloat(getComputedStyle(g).columnGap)||4;
  var w=(g.clientWidth-(cols-1)*gap)/cols;
  g.style.setProperty('--memfs',Math.max(18,Math.min(34,Math.round(w*0.5)))+'px');
}
window.addEventListener('resize',chimpFit);
function renderChimp(){
  $('chimpPanel').innerHTML='<div class="section-title">数字翻牌记忆</div>'
    +'<p class="section-sub">数字亮出来给你看一眼，点掉 1 之后其余全盖住，凭记忆按顺序点完。点错扣一条命，3 命用完结算。原型是京都大学的黑猩猩实验，据说猴子能稳到 9——不是骂人。</p>'
    +'<div class="chimp-body"><div id="chimpStage"></div>'
    +'<div class="lb"><div class="lb-head"><b>翻牌榜</b><span>生涯最高 · 越大越强</span></div>'
    +'<div id="chimpRows"><div class="empty">加载中…</div></div></div></div>';
  chimpIdle();
  soloLb('chimp','chimpRows','个');
}
function chimpIdle(){
  $('chimpStage').innerHTML='<div class="solo-result"><button class="btn primary big" id="chimpGo">开始 · 从 4 个数字起 →</button></div>';
  $('chimpGo').onclick=chimpStart;
}
function chimpStart(){
  soloPost('/api/chimp/start',{},function(err,d){
    if(err){ chimpMsg(err,true); return; }
    CH.tok=d.token; CH.level=d.level; CH.lives=d.lives;
    chimpBoard(d.view); chimpMsg('记住它们的位置，先点 1');
  });
}
function chimpMsg(msg,isErr){ roomStatus('chimpStatus',msg,isErr); }
function chimpBoard(vb){
  var g='<div class="solo-head"><span class="tag">LEVEL '+CH.level+'</span>'
    +'<span class="solo-lives">命 '+livesStr(CH.lives)+'</span></div><div class="mem-grid" id="chimpGrid" style="grid-template-columns:repeat('+vb.cols+',1fr)">';
  for(var i=0;i<vb.cols*vb.rows;i++) g+='<div class="mem-cell" data-i="'+i+'"></div>';
  g+='</div><div class="composer-status" id="chimpStatus"></div>';
  $('chimpStage').innerHTML=g;
  CH.next=1; CH.cells={}; CH.clicks=[]; CH.busy=false;
  var grid=$('chimpGrid');
  grid.setAttribute('data-cols',vb.cols);
  chimpFit();
  vb.cells.forEach(function(c){ CH.cells[c.i]=c.n; grid.children[c.i].textContent=c.n; grid.children[c.i].classList.add('shown'); });
  grid.onclick=function(e){
    var el=e.target.closest('.mem-cell');
    if(el&&!CH.busy) chimpTap(el);
  };
}
function chimpTap(el){
  var i=+el.getAttribute('data-i');
  if(el.classList.contains('done')||CH.cells[i]===undefined) return;
  if(CH.cells[i]!==CH.next){ chimpFail(el); return; }
  CH.clicks.push(i);
  el.classList.add('done');
  if(CH.next===1){
    var grid=$('chimpGrid');
    for(var k=0;k<grid.children.length;k++){
      var c=grid.children[k];
      if(!c.classList.contains('done')&&CH.cells[k]!==undefined){ c.classList.add('dim'); c.textContent=''; }
    }
  }
  CH.next++;
  if(CH.next>CH.level){ CH.busy=true; chimpClear(); }
}
function chimpFail(el){
  CH.busy=true; el.classList.add('bad'); el.textContent='×';
  CH.clicks.push(+el.getAttribute('data-i'));
  var grid=$('chimpGrid');
  for(var k=0;k<grid.children.length;k++){
    var c=grid.children[k];
    if(CH.cells[k]!==undefined&&!c.classList.contains('done')&&c!==el) c.classList.add('shown');
  }
  chimpMsg('点错了，看清楚正确位置',true);
  var clicksSnapshot=CH.clicks;   // A-36：快照比对，切走/重开后旧一局的延迟交卷作废
  setTimeout(function(){ if(CH.clicks===clicksSnapshot&&CH.busy) chimpClear(); },1200);
}
function chimpClear(){
  soloPost('/api/chimp/clear',{token:CH.tok,answer:CH.clicks},function(err,d){
    if(err){
      CH.busy=false;
      if(/过期|重新开始/.test(err)){ chimpIdle(); chimpMsg('这一局过期了，点「开始」来一局新的',true); return; }
      chimpMsg(err,true); return;
    }
    if(d.ok){ CH.level=d.level; CH.lives=d.lives; chimpBoard(d.view); chimpMsg('过！下一关 '+d.level+' 个'); }
    else if(d.over){ soloOver('chimpStage','chimp','数字翻牌记忆','个',d,d.gain,chimpStart); }
    else { CH.level=d.level; CH.lives=d.lives; chimpBoard(d.view); chimpMsg('同关再来一题 · 剩 '+d.lives+' 命',true); }
  });
}

/* ---- seq ---- */
// SQ = 顺序记忆的当前局：pads=本轮灯序（要按的位置下标），pos=已按对几步；
// timers=演示动画用的一串 setTimeout，切视图/重开必须全部清掉，否则旧灯会闪到新局上。
var SQ={tok:null,level:0,lives:3,pads:[],pos:0,busy:false,timers:[]};
function seqStop(){ SQ.timers.forEach(clearTimeout); SQ.timers=[]; SQ.busy=false; }
function renderSeq(){
  $('seqPanel').innerHTML='<div class="section-title">顺序记忆</div>'
    +'<p class="section-sub">九宫格的灯按顺序闪，看完原样按下来。每过一关多闪一步，按错扣一条命，3 命用完结算。</p>'
    +'<div id="seqStage"></div>'
    +'<div class="lb"><div class="lb-head"><b>顺序榜</b><span>生涯最长连对</span></div>'
    +'<div id="seqRows"><div class="empty">加载中…</div></div></div>';
  seqIdle();
  soloLb('seq','seqRows','步');
}
function seqIdle(){
  $('seqStage').innerHTML='<div class="solo-result"><button class="btn primary big" id="seqGo0">开始 · 从 1 步起 →</button></div>';
  $('seqGo0').onclick=seqStart;
}
function seqStart(){
  soloPost('/api/seq/start',{},function(err,d){
    if(err){ seqMsg(err,true); return; }
    SQ.tok=d.token; SQ.level=d.level; SQ.lives=d.lives;
    seqShow(d.view.pads);
  });
}
function seqMsg(msg,isErr){ roomStatus('seqStatus',msg,isErr); }
function seqShow(pads){
  seqStop(); SQ.pads=pads; SQ.pos=0; SQ.busy=true;
  $('seqStage').innerHTML='<div class="solo-head"><span class="tag">LEVEL '+SQ.level+'</span>'
    +'<span class="solo-lives">命 '+livesStr(SQ.lives)+'</span></div>'
    +'<div class="seq-pads" id="seqPads">'
    +Array.apply(null,Array(9)).map(function(_,i){ return '<button class="seq-pad" data-p="'+i+'"></button>'; }).join('')
    +'</div><div class="composer-status" id="seqStatus"></div>';
  seqMsg('看好了，'+pads.length+' 步');
  pads.forEach(function(p,k){
    SQ.timers.push(setTimeout(function(){
      var el=$('seqPads').children[p];
      el.classList.add('lit');
      SQ.timers.push(setTimeout(function(){ el.classList.remove('lit'); },260));
      if(k===pads.length-1) SQ.timers.push(setTimeout(function(){ SQ.busy=false; seqMsg('到你了，照着按'); },340));
    },500+k*520));
  });
  $('seqPads').onclick=function(e){
    var el=e.target.closest('.seq-pad');
    if(el&&!SQ.busy) seqTap(+el.getAttribute('data-p'),el);
  };
}
function seqTap(p,el){
  if(p!==SQ.pads[SQ.pos]){
    el.classList.add('bad'); SQ.busy=true;   // 按错：红色停住 450ms 再交卷，不然重绘太快看不见
    setTimeout(seqClear,450);
    return;
  }
  el.classList.add('press');                  // 按对：绿闪确认，240ms 后熄掉（不熄会一直亮着）
  setTimeout(function(){ el.classList.remove('press'); },240);
  SQ.pos++;
  if(SQ.pos>=SQ.pads.length){ SQ.busy=true; setTimeout(seqClear,300); }  // 收官绿闪也要停留一下
}
function seqClear(){
  // 按对=整条答案；按错=只交对的前缀（长度不够，服务端自然判负）
  soloPost('/api/seq/clear',{token:SQ.tok,answer:SQ.pads.slice(0,SQ.pos)},function(err,d){
    if(err){ SQ.busy=false; seqMsg(err,true); return; }
    if(d.ok){ SQ.level=d.level; SQ.lives=d.lives; seqShow(d.view.pads); }
    else if(d.over){ soloOver('seqStage','seq','顺序记忆','步',d,d.gain,seqStart); }
    else { SQ.level=d.level; SQ.lives=d.lives; seqShow(d.view.pads); seqMsg('按错了，同关重来 · 剩 '+d.lives+' 命',true); }
  });
}

/* ---- hongbao（官方红包）---- */
// HB = 官方红包（全站一份，不在房间里）：info=/api/state 下发的 {active,poolLeft,online}；
// grabbed={包 id: 抢到的分}（落 gq-hb-grabbed，防刷新后重复抢、重复提醒），
// alerted=已播报过的包 id（同一包只弹一次），alertTimer=播报条 10 秒自动收起的句柄；
// lastId 目前无读写点（历史字段）。
var HB={info:null,grabbed:{},lastId:'',alerted:'',alertTimer:null};
try{ HB.grabbed=JSON.parse(localStorage.getItem('gq-hb-grabbed')||'{}')||{}; }catch(e){}
function hbSaveGrabbed(){ try{ localStorage.setItem('gq-hb-grabbed',JSON.stringify(HB.grabbed)); }catch(e){} }
/* 房间状态文案改由服务端 alive/ended/wait 驱动，见 renderRooms */
var HB_GAME={gomoku:'五子棋',spy:'谁是卧底',draw:'你画我猜',duel:'手速对决',ddz:'斗地主',mj:'璃魂麻将',liar:'骗子酒馆',hb:'官方红包'};
// 全局心跳（10 秒一拍，见文件末尾的 setInterval）：一次拿两样东西——
// /api/state 顺手替服务端记「我在线」（红包按在线人数触发，所以必须带 pass/sig），
//   还带 notices（公告/bug，交给 js/notice.js 按数据签名决定要不要重建）与 amIAdmin；
// 另一路 /api/rooms 是大厅列表。失败一律静默：心跳挂掉不该打断任何操作。
function hbLoop(){
  if(S.bootFailed) passBoot();   // boot 自愈重试：写盘故障/重启恢复后 10s 内自动续上登录态
  var q=(S.PASS&&S.PASS.id)?('?pass='+encodeURIComponent(S.PASS.id)+'&sig='+encodeURIComponent(S.PASS.sig)):'';
  fetch('/api/state'+q).then(function(r){ return r.json(); }).then(function(d){
    if(d.hb) hbApply(d.hb);
    renderNotices(d.notices, d.amIAdmin);   // 内部按数据签名跳过无变化重建，不打断输入
  }).catch(function(){});
  fetch('/api/rooms').then(function(r){ return r.json(); }).then(function(d){
    S.ROOMS=d.rooms||[]; if(S.view==='home'){ renderRooms(); renderHomeResume(); }
  }).catch(function(){});
}
function hbBindOnce(){
  var f=$('hbFloat'), a=$('hbAlert');
  if(f&&!f.dataset.bound){
    f.dataset.bound='1';
    f.addEventListener('click',function(){ if(HB.info&&HB.info.active){ hbGrabDirect(); hbAlertHide(); } });
    f.addEventListener('keydown',function(e){ if(e.key==='Enter'||e.key===' '){ e.preventDefault(); f.click(); } });
  }
  if(a&&!a.dataset.bound){
    a.dataset.bound='1';
    var go=$('hbAlertGo'), x=$('hbAlertClose');
    if(go) go.addEventListener('click',function(){ hbGrabDirect(); hbAlertHide(); });
    if(x) x.addEventListener('click',hbAlertHide);
  }
}
/* 开包播报：同一包只弹一次，10 秒收起，右下浮标常驻兜底 */
function hbAnnounce(act){
  var a=$('hbAlert'); if(!a) return;
  if(HB.alerted===act.id) return;
  HB.alerted=act.id;
  if(HB.grabbed[act.id]!=null) return;              // 抢过的包不再打扰
  notify('红包开抢 '+act.total+' 分!',true);        // 拍板口 17:切走的也能被拉回来
  $('hbAlertAmt').textContent=fmt(act.total)+' 分';
  $('hbAlertPieces').textContent=act.nPieces;
  $('hbAlertSec').textContent=Math.max(0,Math.round((act.endsAt-Date.now())/1000));
  a.classList.remove('out'); a.hidden=false;
  a.style.animation='none'; void a.offsetWidth; a.style.animation='';
  var f=$('hbFloat');
  if(f){ f.classList.remove('burst'); void f.offsetWidth; f.classList.add('burst'); }
  clearTimeout(HB.alertTimer);
  HB.alertTimer=setTimeout(hbAlertHide,10000);
}
function hbAlertHide(){
  var a=$('hbAlert'); if(!a||a.hidden) return;
  a.classList.add('out');
  clearTimeout(HB.alertTimer);
  setTimeout(function(){ a.hidden=true; a.classList.remove('out'); },360);
}
function hbApply(info){
  HB.info=info;
  var f=$('hbFloat');
  hbBindOnce();
  if(f){
    if(info.active){
      f.hidden=false;
      var mine=HB.grabbed[info.active.id];
      if(mine!=null){
        f.classList.add('mine'); f.classList.remove('burst');
        f.innerHTML='已抢<br>'+fmt(mine)+' 分';
        f.setAttribute('aria-label','这轮红包你抢到 '+mine+' 分，再点可查看提示');
      } else {
        f.classList.remove('mine');
        f.innerHTML='红包<br>开抢<span class="hb-float-sec" id="hbFloatSec">--s</span>';
        f.setAttribute('aria-label','官方红包开抢中，点一下直接抢');
      }
      hbAnnounce(info.active);
      hbTick();
    } else {
      f.hidden=true;
      hbAlertHide();
      if(HB.alerted&&HB.grabbed[HB.alerted]==null) toastInfo('这轮红包结束了 · 没抢到就等下一包');
      HB.alerted='';
    }
  }
  var card=document.querySelector('.module[data-go="hb"]');
  if(card) card.classList.toggle('hb-live',!!(info.active&&(info.active.endsAt-Date.now())>0));
  if(S.view==='hb') renderHb();
}
// 本地倒计时：只用 HB.info.active.endsAt 与 Date.now() 算差，不发请求；
// 它不随视图停，因为悬浮球和首页卡片随时都在倒数。
function hbTick(){
  var act=HB.info&&HB.info.active;
  var s=act?Math.max(0,Math.round((act.endsAt-Date.now())/1000)):0;
  var f=$('hbFloat');
  if(f&&!f.hidden&&act){
    if(!f.classList.contains('mine')&&s<15) f.style.opacity=s<5?'0.4':'0.8';  // 要没了，暗下来催一手
    else f.style.opacity='';
    var fs=$('hbFloatSec'); if(fs) fs.textContent=s+'s';
    var as=$('hbAlertSec'); if(as) as.textContent=s;
  }
  if(act&&s<=0) hbAlertHide();
  var hbCard=document.querySelector('.module[data-go="hb"]');
  if(hbCard) hbCard.classList.toggle('hb-live',!!(act&&s>0));
  if(S.view==='hb'){
    var el=$('hbCount');
    if(el&&act) el.textContent=s+'s';
  }
}
// boot.js 里唯一一个永不暂停的短周期定时器：隐藏页由浏览器自行降频，别加 document.hidden 判断
// （回到前台必须立刻看到正确秒数）。
setInterval(hbTick,500);
function hbGrabDirect(){
  // 任意视图一键抢：单人游戏玩到一半点悬浮球/播报条，绝不跳页打断
  if(!HB.info||!HB.info.active) return;
  if(!S.PASS||!S.PASS.id){ toastErr('登录通行证才能抢红包'); return; }
  // 2026-11-07 拍板：抢红包必须注册账号；匿名给可理解的引导，不只甩 403
  if(!S.PASS.reg){ toastErr('抢红包要注册账号：匿名通行证只能围观，点右上角头像注册后就能抢'); return; }
  if(HB.grabbed[HB.info.active.id]!=null){ toastInfo('这轮已经抢过了 · +'+fmt(HB.grabbed[HB.info.active.id])+' 分'); return; }
  roomPost('/api/hb/grab',{pass:S.PASS.id,sig:S.PASS.sig},function(err,d){
    if(err){ toastErr(err); return; }
    if(HB.info&&HB.info.active){ HB.grabbed[HB.info.active.id]=d.amt; hbSaveGrabbed(); }
    toastPts(d.amt,'抢红包');
    ptsSet(d.pts);
    if(HB.info&&HB.info.active) HB.info.active.left=d.left;
    HB.lastList=d.list||[];
    hbApply(HB.info);
  });
}
function hbGrab(){
  hbGrabDirect();  // hb 页内的大按钮同款逻辑，结果都走 toast，hbApply 会刷新页面
}
function renderHb(){
  var p=$('hbPanel'); if(!p) return;
  var info=HB.info||{poolLeft:null,online:0};
  var act=info.active;
  var html='<div class="section-title">官方红包</div>'
    +'<p class="section-sub">在线满 3 人，随机时间开一局：'+(act?('现在就有一包在桌上！'):'满 3 人在线后随机 8-20 分钟开一包，包的大小跟着在场人数走（每人头 8-12 分，单包封顶 120），拆 3-5 份拼手气。每日全站额度 600 分，发完即止。')+'</p>'
    +'<div class="hb-stage">';
  if(act){
    var mine=HB.grabbed[act.id];
    html+='<div class="hb-big'+(mine!=null?'':' on')+'">'
      +(mine!=null
        ?('<b>+'+fmt(mine)+' 分</b><span>这个红包你已经抢过了</span>')
        :('<b>'+act.total+' 分</b><span>拆 '+act.nPieces+' 份 · 剩 '+act.left+' 份 · <span id="hbCount">--s</span></span>'))
      +'</div>';
    if(mine==null) html+=(S.PASS&&S.PASS.reg)
      ? '<button class="btn primary big" id="hbGo">拼手气，抢 →</button>'
      : '<div class="hint" style="display:block;margin-top:10px">匿名通行证只能围观：注册账号后即可抢红包（右上角头像进注册）</div>';
  } else {
    html+='<div class="hb-big"><b>--</b><span>还没开包 · 在线 '+info.online+' 人'+(info.online<3?'（差 '+(3-info.online)+' 人）':'（已达标，随机开）')+'</span></div>';
  }
  html+='<div class="hint" style="margin-top:14px;display:block">今日红包池剩余 <b>'+(info.poolLeft!=null?info.poolLeft:'?')+'</b> 分 · 当前在线 '+info.online+' 人</div>';
  if(HB.lastList&&HB.lastList.length&&(act&&HB.grabbed[act.id]!=null)){
    html+='<div class="hb-list">'+HB.lastList.map(function(x){
      return '<div class="d-item"><b>'+esc(x.name)+'</b>'+x.amt+' 分</div>';
    }).join('')+'</div>';
  }
  html+='</div><div class="composer-status" id="hbStatus"></div>';
  p.innerHTML=html;
  var go=$('hbGo'); if(go) go.onclick=hbGrab;
  hbTick();
}
// 大厅行只来自 /api/rooms（服务端已滤掉僵尸房）：alive=false 但已结束/出结果的仍列出，好让人回去看结果；
// 整行点击 = 进房，名字上的 data-pub 靠 document 层委托先一步截走（见下面 box.onclick 的让路）。
function renderRooms(){
  var box=$('roomsBox'); if(!box) return;
  var rows=(S.ROOMS||[]).filter(function(r){
    return r.game==='hb'||r.alive!==false||r.ended||r.status==='over'||r.status==='results'||r.phase==='over';
  });
  var html='<div class="feed-head"><span class="tag">活跃房间 · 点一行就进</span><span class="hint">只显示还有人的房，整行都能点（加入 / 观战 / 看结果）</span></div>';
  if(!rows.length){ html+='<div class="hint">现在没人在房里。开一个：点上面的游戏卡片 → 创建房间 → 回来这就挂上大厅了。</div>'; }
  rows.forEach(function(r){
    var label=HB_GAME[r.game]||r.game;
    var over=!!(r.ended||r.phase==='over'||r.status==='over'||r.status==='results');
    var alive=r.alive!==false;
    var n=r.n||0, cap=r.cap||0;
    var stat, actTxt;
    if(r.game==='hb'){ stat='全站'; actTxt='去蹲 →'; }
    else if(!alive){ stat=over?'已结束':'已散场'; actTxt='看结果 →'; }
    else if(r.status==='lobby'||r.status==='waiting'){ stat='等开局'+(r.wait?' · 还差 '+r.wait+' 人':''); actTxt='加入 →'; }
    else if(over){ stat='出结果了'; actTxt='看结果 →'; }
    else { stat='对局中'; actTxt='观战 →'; }
    var avs=r.avs||[], pids=r.pids||[], nps=r.nps||[], hons=r.hons||[];
    // 大厅行整行是「进房」，所以 data-pub 只挂在名字上（不挂 chip/行），并且在行处理器里先让路给档案；
    // 匿名（pid=null）就是一段死文本，点了还是照常进房。
    var names=(r.names||[]).map(function(x,i){
      var p={name:x,av:avs[i],pid:pids[i]||null,np:nps[i]||null,h:hons[i]||null};
      return avImg(p.av,p.name)+seatNameHtml(p);
    }).join('、');
    var who=r.game==='hb'?('在线 '+n+' 人'):(!alive?'没人了':(n+'/'+cap+' 人在房'));
    var meta=who+' · '+stat;
    var main=(actTxt==='加入 →'||actTxt==='去蹲 →');
    var goCode=r.game==='hb'?'hb':esc(r.code), goGame=r.game;
    var btn='<button class="btn small'+(main?' primary':'')+'"'
      +' data-room-go="'+goCode+'" data-room-game="'+goGame+'">'+actTxt+'</button>';
    html+='<div class="hb-roomrow roomrow-go'+(alive?'':' roomrow-cold')+'" role="button" tabindex="0"'
      +' aria-label="'+esc(label+' · '+meta+' · '+actTxt.replace(' →',''))+'"'
      +' data-room-go="'+goCode+'" data-room-game="'+goGame+'"><span class="tag">'+label+'</span>'
      +'<span style="flex:1">'+(r.game==='hb'?'不用房号 · 全站一起抢':(names||(!alive?'人都走了':'（虚位以待）')))+'</span>'
      +'<span class="hint">'+meta+'</span>'+btn+'</div>';
  });
  box.innerHTML=html;
  box.onclick=function(e){
    // 名字 span 在进房按钮（整行 roomrow-go）内部：点了戴铭牌 / 有通行证的人名，
    // 应该只开档案，不能顺手把房也进了（全局 [data-pub] 委托在 document 层，比这里晚一步）。
    if(e.target&&e.target.closest&&e.target.closest('[data-pub]')) return;
    var b=e.target.closest('[data-room-go]');
    if(!b) return;
    openRoom(b.getAttribute('data-room-game'), b.getAttribute('data-room-go'));
  };
  box.onkeydown=function(e){
    if(e.key!=='Enter'&&e.key!==' ') return;
    if(e.target&&e.target.tagName==='BUTTON') return;
    var row=e.target&&e.target.closest?e.target.closest('[data-room-go]'):null;
    if(row){ e.preventDefault(); row.click(); }
  };
}

/* ============================================================
   首页「正在进行」「最近玩过」「分区快捷条」（2026-11-15，DESIGN §5.1）
   数据全部来自本机真实痕迹，不伪造来源：
   · 可恢复牌桌 = room.js 的 `gq-<game>-away`（ddz/mj/liar 暂离时写）或各游戏
     自己的 `gq-<game>` 会话（{room,token}，刷新续坐用）；
   · 只有 /api/rooms 里还查得到、且房间还活着（alive 且未结束）才列——过期房点了
     也是白点，不如不显示（S.ROOMS 由 10s 心跳维护，空数组 = 还没取到，不当终态）；
   · 单人进行中 = 肉鸽 / 扫雷 / 小测的本地存档（真的有未完成的一局）；
   · 「最近玩过」由 showView 记录，只认真实访问，最多 3 条。
   ============================================================ */
var RECENT_KEY='gq-recent';
var VIEW_LABEL={quiz:'群内小测',reaction:'反应速度',gacha:'表情包抽卡',board:'留言板',
  gomoku:'线上五子棋',gomokuai:'五子棋 AI',spy:'谁是卧底',draw:'你画我猜',duel:'手速对决',
  chimp:'数字翻牌记忆',num:'验证码记忆',seq:'顺序记忆',mines:'扫雷',hb:'官方红包',
  ddz:'斗地主',mj:'璃魂麻将',lianli:'连连看',stocks:'游戏股',liar:'骗子酒馆',rogue:'肉鸽牌局'};
/* 可恢复房间的游戏白名单：**必须与 /api/rooms 的遍历列表一致**
   （app.py 只遍历 gomoku/spy/draw/duel/ddz/mj/liar）。lianli 虽有房间与房号接口，
   但大厅接口不枚举它 → roomAlive() 永远 false，列进来也只是死分支；要支持得改后端，
   本批按「不改后端」的边界不做（ISSUES I-43 已记）。 */
var RESUME_ROOM_GAMES=['mj','ddz','liar','gomoku','spy','draw','duel'];
function lsJson(k){ try{ return JSON.parse(localStorage.getItem(k)||'null'); }catch(e){ return null; } }
function lsJsonSave(k,v){ try{ localStorage.setItem(k,JSON.stringify(v)); }catch(e){} }
function recentLoad(){
  var a=lsJson(RECENT_KEY);
  if(Object.prototype.toString.call(a)!=='[object Array]') return [];
  /* 双重过滤：VIEW_LABEL 管「是不是玩法」，S.VIEWS 管「是不是真视图」。
     历史脏数据里可能有 gomokuai（它没有 #view-gomokuai，点进去会全屏空白）。 */
  return a.filter(function(x){
    return typeof x==='string' && VIEW_LABEL[x] && S.VIEWS.indexOf(x)>=0;
  });
}
function recentPush(v){
  if(!VIEW_LABEL[v] || S.VIEWS.indexOf(v)<0) return;   // 首页 / 档案 / 非视图不进「最近玩过」
  var a=recentLoad().filter(function(x){ return x!==v; });
  a.unshift(v); lsJsonSave(RECENT_KEY,a.slice(0,8));
}
function roomAlive(code){
  return (S.ROOMS||[]).some(function(r){
    return String(r.code)===String(code) && r.alive!==false
      && !(r.ended||r.phase==='over'||r.status==='over'||r.status==='results');
  });
}
/* 有暂离记录优先（那是明确「我按了暂离」的座位），其次才是会话记录；最多 2 条 */
function resumeRooms(){
  var out=[];
  RESUME_ROOM_GAMES.forEach(function(g){
    var a=awayLoad(g)||lsJson('gq-'+g);
    if(!a||!a.room||!a.token) return;
    if(!roomAlive(a.room)) return;
    out.push({v:g,room:String(a.room)});
  });
  return out.slice(0,2);
}
function resumeSolo(){
  var out=[];
  var rg=lsJson('gq-rogue-live'); if(rg&&rg.token) out.push({v:'rogue',note:'上次那局还没兑现'});
  var mn=lsJson('gq-mines-live'); if(mn&&mn.tok) out.push({v:'mines',note:'雷区存档还在'});
  var qz=lsJson('gq-quiz-progress');
  if(qz&&qz.answers&&qz.answers.length) out.push({v:'quiz',note:'答到第 '+((qz.idx||0)+1)+' 题'});
  return out.slice(0,2);
}
/* 区域整体不占位：没有可恢复内容且没有最近记录时直接 hidden，不摆「暂无」空卡（DESIGN §5.1） */
function renderHomeResume(){
  var box=$('homeResume'); if(!box) return;
  var rooms=resumeRooms();
  var solo=resumeSolo().filter(function(e){ return !rooms.some(function(r){ return r.v===e.v; }); });
  var shown=rooms.concat(solo);
  var recent=recentLoad().filter(function(v){
    return !shown.some(function(e){ return e.v===v; });
  }).slice(0,3);
  if(!shown.length&&!recent.length){ box.hidden=true; box.innerHTML=''; return; }
  var html='';
  if(shown.length){
    html+='<h2 class="group-label">正在玩 <span>点一下接着来</span></h2>';
    rooms.forEach(function(e){
      html+='<button class="hs-row" type="button" data-resume-go="'+esc(e.v)+'" data-resume-room="'+esc(e.room)+'">'
        +'<span class="hs-game">'+esc(VIEW_LABEL[e.v])+'</span>'
        +'<span class="hs-room">#'+esc(e.room)+'</span>'
        +'<span class="hs-act">回到牌桌 →</span></button>';
    });
    solo.forEach(function(e){
      html+='<button class="hs-row" type="button" data-resume-go="'+esc(e.v)+'">'
        +'<span class="hs-game">'+esc(VIEW_LABEL[e.v])+'</span>'
        +'<span class="hs-room">'+esc(e.note)+'</span>'
        +'<span class="hs-act">继续 →</span></button>';
    });
  }
  if(recent.length){
    html+='<div class="hr-wrap"><span class="hr-kicker">最近玩过</span>'
      +recent.map(function(v){
        return '<button class="hr-chip" type="button" data-resume-go="'+esc(v)+'">'
          +'<span class="hr-dot"></span>'+esc(VIEW_LABEL[v])+'</button>';
      }).join('')+'</div>';
  }
  box.innerHTML=html; box.hidden=false;
  if(!box.dataset.bound){
    box.dataset.bound='1';
    box.addEventListener('click',function(e){
      var b=e.target.closest&&e.target.closest('[data-resume-go]'); if(!b) return;
      var v=b.getAttribute('data-resume-go'), code=b.getAttribute('data-resume-room')||'';
      if(code) openRoom(v,code);       // 与大厅行同一个入口函数（见 openRoom 注释）
      else showView(v);                // 「最近玩过 / 单人进行中」没有房号，只切视图
    });
  }
}
/* 分区快捷条当前分区：滚动时给 sticky 条上的链接打 aria-current（DESIGN §5.1）。
   只在 ≤1023（sticky 条出现）时生效；桌面 tabs 不 sticky、侧栏与主列纵向并行，
   按 y 坐标判断必然误判，所以桌面直接清空选中态。
   只读 rect，不改布局；同一帧内最多一次（scroll → rAF）。 */
function initHomeTabs(){
  var nav=document.querySelector('#view-home .pc-tabs'); if(!nav) return;
  var links=[].slice.call(nav.querySelectorAll('a[href^="#"]'));
  if(!links.length) return;
  var targets=links.map(function(a){ return document.getElementById(a.getAttribute('href').slice(1)); });
  var ticking=false, last=-1;
  function clear(){
    links.forEach(function(a){ a.removeAttribute('aria-current'); });
    last=-1;
  }
  function sync(){
    ticking=false;
    if(S.view!=='home' || window.innerWidth>1023){ clear(); return; }
    var active=0, probe=120;                 // probe ≈ sticky 条高 + 呼吸边
    for(var i=0;i<targets.length;i++){
      var t=targets[i]; if(!t) continue;
      if(t.getBoundingClientRect().top-probe<=0) active=i;
    }
    /* 滚到底时最后一屏可能永远够不到 probe（末尾分区短于视口）：直接认最后一项 */
    var se=document.scrollingElement||document.documentElement;
    if(se && (window.innerHeight+se.scrollTop) >= se.scrollHeight-4) active=targets.length-1;
    if(active===last) return; last=active;
    links.forEach(function(a,i){
      if(i===active) a.setAttribute('aria-current','true'); else a.removeAttribute('aria-current');
    });
  }
  window.addEventListener('scroll',function(){
    if(ticking) return; ticking=true; window.requestAnimationFrame(sync);
  },{passive:true});
  window.addEventListener('resize',sync);
  sync();
}

var RINV_GAMES=['spy','draw','duel','ddz','mj','lianli','liar'];var RINV={};  // 邀请房号读走即清地址栏，通行证就绪后自动进房
function gInit(){
  var m=location.search.match(/[?&]gomoku=(\d{4})/);
  G.urlCode=m?m[1]:'';
  RINV={};
  RINV_GAMES.forEach(function(g){
    var mm=location.search.match(new RegExp('[?&]'+g+'=(\\d{4})'));
    if(mm) RINV[g]=mm[1];
  });
  if(G.urlCode||Object.keys(RINV).length){
    // 邀请链接一次性：房间号读走就清出地址栏，刷新不再自动进房
    try{ var q=location.search.slice(1).split('&').filter(function(x){
      var key=x.split('=')[0]; return x && key!=='gomoku' && RINV_GAMES.indexOf(key)<0;
    });
      history.replaceState(null,'',location.pathname+(q.length?'?'+q.join('&'):'')); }catch(e){}
  }
  window.addEventListener('pagehide',function(){ gBeaconLeave('passive'); });
  window.addEventListener('resize',function(){
    if(S.view==='gomoku'&&G.view) gSetupCanvas();
  });
}


/* ---------- duel ---------- */
// DUL = 手速对决的房间态：room/token=房号与座位凭证（落 gq-duel，刷新可回桌）；
// view=最近一次服务端 state；poll=轮询句柄（armed 600ms / 其它 2000ms）；key=上次渲染的状态指纹；
// goTimer=本地「变绿」定时器；roundKey/clicked/green/speed/booted 是表现层去重标记；
// greenAt=本地看到绿灯的时刻，点击时上报 rt=now-greenAt；服务端优先采用这个本地反应时
// （只在 50ms ~ 到包时差+120ms 的物理可行区间内收），再按 ms 排名。
var DUL={room:null,token:null,view:null,poll:null,key:'',goTimer:null};
function dulStopPoll(){ if(DUL.poll){ clearInterval(DUL.poll); DUL.poll=null; } dulClearTimer(); }
function dulClearTimer(){ if(DUL.goTimer){ clearTimeout(DUL.goTimer); DUL.goTimer=null; } }
function dulSave(){ try{ localStorage.setItem('gq-duel',JSON.stringify({room:DUL.room,token:DUL.token})); }catch(e){} }
function dulLoad(){ var s=null; try{ s=JSON.parse(localStorage.getItem('gq-duel')||'null'); }catch(e){} DUL.room=(s&&s.room)||null; DUL.token=(s&&s.token)||null; }
// 节流靠「按 status 换间隔」＋回调里的守卫（S.view / document.hidden）：
// 切走时 showView 已经停表，这里的守卫是给后台标签页留的第二道保险。
function dulPollFast(){ if(DUL.poll){ clearInterval(DUL.poll); } DUL.poll=setInterval(function(){ if(S.view!=='duel'||document.hidden) return; dulFetch(true); },600); }
function dulPollSlow(){ if(DUL.poll){ clearInterval(DUL.poll); } DUL.poll=setInterval(function(){ if(S.view!=='duel'||document.hidden) return; dulFetch(true); },2000); }
// 404 由 roomPollSafe 翻成 gone：房间被回收/过期，属正常终态（清本地房号 + 提示重开），
// 不要当网络错误处理。
function dulFetch(quiet){
  roomPollSafe('/api/duel/state?room='+encodeURIComponent(DUL.room)+'&token='+encodeURIComponent(DUL.token||''),function(d,gone){
    if(gone){ DUL.room=null;DUL.token=null;dulSave();renderDuel();roomStatus('duelStatus','上次的房间已经过期了',true); return; }
    if(d) dulApply(d.state);
  },quiet);
}
// 状态收敛：roundKey 变了才重排本地计时器；key 相同就整段跳过（不重画 = 不打断点击）。
// myGain 只在 status 首次进入 results 时弹一次（DUL.booted 去重），并立刻 passBoot 同步积分。
function dulApply(st){
  DUL.view=st;
  var roundKey=st.round+':'+(st.goAt||'');
  if(roundKey!==DUL.roundKey){
    DUL.roundKey=roundKey;
    DUL.clicked=false; DUL.green=false;
    dulClearTimer();
    if(st.status==='armed'&&st.goAt){
      var wait=Math.max(0,st.goAt-st.serverNow);
      DUL.goTimer=setTimeout(function(){ DUL.green=true; DUL.greenAt=Date.now(); dulRender(); },wait);
    }
  }
  var key=JSON.stringify([st.status,st.round,st.results,st.players.map(function(p){ return p.here?'1':'0'; }).join(''),st.you&&st.you.clicked]);
  var speed=(st.status==='armed')?'fast':'slow';
  if(DUL.speed!==speed){ DUL.speed=speed; (speed==='fast'?dulPollFast:dulPollSlow)(); }
  if(key===DUL.key) return;
  DUL.key=key;
  dulRender();
  if(st.status==='results'&&S.PASS&&!DUL.booted){ DUL.booted=true; toastGrant(st.myGain,'手速对决',st.myHardship); passBoot(); }
  if(st.status!=='results') DUL.booted=false;
}
function dulRender(){
  var st=DUL.view, host=$('duelGame');
  if(!st||!host) return;
  var html=roomTopHtml('duel',st)
    +roomPlayersHtml(st.players,function(){ return ''; });
  if(st.status==='lobby'){
    html+='<div class="hint" style="margin:14px 0">人到齐后，任何人点下面这块板：板子会随机在 1.5~4 秒内变绿，变绿瞬间抢点，服务端按到达顺序排名。前 30 轮/天记积分。</div>'
      +(DUL.token
        ?'<div class="duel-panel is-idle" id="dulPanel"><div class="r-kicker">ready</div><div class="r-big">—</div><div class="r-tip">点这里开一轮</div></div>'
        :'<div class="duel-panel is-idle"><div class="r-kicker">ready</div><div class="r-big">观战中</div><div class="r-tip">人满进来的观战位点不了；坐下要等有人退场</div></div>');
  } else if(st.status==='armed'){
    if(!DUL.token){
      html+='<div class="duel-panel is-idle"><div class="r-kicker">round '+st.round+'</div><div class="r-big">观战中</div><div class="r-tip">你在观战位，不能抢点；坐下要等有人退场</div></div>';
    } else {
      var cls=DUL.clicked?'is-done':(DUL.green?'is-go':'is-wait');
      var big=DUL.clicked?'已出手':(DUL.green?'抢！':'···');
      var tip=DUL.clicked?'等其他人交卷（3 秒内没动静就自动结算）':(DUL.green?'就是现在':'屏住呼吸，变绿再点');
      html+='<div class="duel-panel '+cls+'" id="dulPanel"><div class="r-kicker">round '+st.round+'</div><div class="r-big">'+big+'</div><div class="r-tip">'+tip+'</div></div>';
    }
  } else if(st.status==='results'){
    var rows=(st.results||[]).map(function(r){
      var line=r.rank?('#'+r.rank+' · '+r.ms+' ms'):(r.foul?'抢跑':'没点上');
      return '<div class="d-item">'+esc(r.name)+' —— '+line+'</div>';
    }).join('');
    html+='<div class="dresults d-list">'+rows+'</div>'
      +'<div class="g-actions" style="justify-content:flex-start;margin-top:12px"><button class="btn primary" data-dact="arm">再来一轮 →</button></div>';
  }
  html+='<div class="g-actions" style="justify-content:flex-start;margin-top:12px"><button class="btn ghost small" data-dact="exit">退出房间</button></div>';
  host.innerHTML=html;
  var panel=$('dulPanel');
  if(panel&&!DUL.clicked){
    panel.onclick=function(){
      if(st.status==='armed'){ DUL.clicked=true; dulRender(); roomPost('/api/duel/click',{room:DUL.room,token:DUL.token,round:st.round,
        rt:(DUL.greenAt?Math.max(0,Math.round(Date.now()-DUL.greenAt)):null)},function(err,d){ if(err){ DUL.clicked=false; roomStatus('duelStatus',err,true); } else dulApply(d.state); }); }
      else if(st.status==='lobby'){ roomPost('/api/duel/arm',{room:DUL.room,token:DUL.token},function(err,d){ if(err) roomStatus('duelStatus',err,true); else dulApply(d.state); }); }
    };
  }
}
function renderDuel(){
  var p=$('duelPanel');
  dulLoad(); dulStopPoll(); DUL.key=''; DUL.clicked=false; DUL.green=false; DUL.speed=null; DUL.roundKey='';
  var q=roomUrlCode('duel');
  if(!DUL.room){
    p.innerHTML=roomLobbyHtml({title:'手速对决',pfx:'duel',
      sub:'2-8 人同一间房。板子随机变绿，变绿那瞬间抢点，服务端按到达顺序排名：第一名 +10，依次递减。每天前 30 轮记积分。',
      urlCode:q})
      +'<div class="lb" style="margin-top:20px"><div class="lb-head"><b>手速榜</b><span>生涯最快 · 新纪录本地计时 / 旧纪录含网络</span></div><div id="duelRows"><div class="empty">加载中…</div></div></div>'
      +'<div class="lb" style="margin-top:14px"><div class="lb-head"><b>本周最快</b><span>每周一清零，人人有机会</span></div><div id="duelWeekRows"><div class="empty">加载中…</div></div></div>';
    $('duelCreate').onclick=dulCreate; $('duelJoin').onclick=dulJoin;
    if(q) $('duelCode').value=q;
    if(presetName()) $('duelName').value=presetName();
    loadLeaderboard('duel','duelRows',function(x){
      return '<div class="d-item"><b>'+hname(x.name,x.h)+'</b>'+x.ms+' ms · '+esc(x.tier)+' · '+duelCalTag(x.cal)+'</div>';
    });
    loadLeaderboard('duel&span=week','duelWeekRows',function(x){
      return '<div class="d-item"><b>'+hname(x.name,x.h)+'</b>'+x.ms+' ms · '+duelCalTag(x.cal)+'</div>';
    });
    return;
  }
  p.innerHTML='<div id="duelGame"></div><div class="composer-status" id="duelStatus"></div>';
  dulFetch();
  dulPollSlow();
}
function dulCreate(){
  var name=$('duelName').value.trim();
  if(!name){ roomStatus('duelStatus','先起个名',true); return; }
  roomPost('/api/duel/create',{name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('duelStatus',err,true); return; }
    DUL.room=d.room; DUL.token=d.token; dulSave(); renderDuel();
  });
}
function dulJoin(){
  var name=$('duelName').value.trim(), code=$('duelCode').value.trim();
  if(!name){ roomStatus('duelStatus','先起个名',true); return; }
  if(!/^\d{4}$/.test(code)){ roomStatus('duelStatus','房间号是 4 位数字',true); return; }
  roomPost('/api/duel/join',{room:code,name:name,token:DUL.token||'',pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('duelStatus',err,true); return; }
    DUL.room=d.room; DUL.token=d.token; dulSave(); renderDuel();
    if(d.spectator) roomStatus('duelStatus','局已经开了或人满了，你现在是观战位');
  });
}
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  var b=e.target.closest('[data-dact]');
  if(!b) return;
  var act=b.getAttribute('data-dact');
  if(act==='arm'){ roomPost('/api/duel/arm',{room:DUL.room,token:DUL.token},function(err,d){ if(err) roomStatus('duelStatus',err,true); else if(d.state) dulApply(d.state); }); }
  else if(act==='exit'){ roomPost('/api/room/leave',{game:'duel',room:DUL.room,token:DUL.token},function(){}); DUL.room=null;DUL.token=null;dulSave();renderDuel(); }
});

/* ---------- draw ---------- */
// DRW = 你画我猜的房间态：room/token 落 gq-draw；view=服务端 state 快照；poll=500ms 轮询句柄；
// strokes=已确认笔画（按 seq-1 下标就位，空洞代表还缺包）；lastSeq=下一个期望序号，
//   服务端回的 strokesLen 是权威值：只许它把我们拉回去，不许我们凭空前进；
// clearSeq=服务端「清空」计数（变了就整块重画）；cur=正在画的这一笔（本地未确认）；
// q/inflight=串行上传队列（add/undo/clear 必须同序到达）；batchTimer=250ms 合批；
// roundTimer 目前无赋值点（历史字段，只由 drwStopTimers 兜底清理）。
var DRW={room:null,token:null,view:null,poll:null,key:'',strokes:[],lastSeq:0,clearSeq:0,round:0,
         color:'#1F2933',w:4,cur:null,batchTimer:null,roundTimer:null,cv:null,ctx:null,cw:0,ch:0,booted:false,
         q:[],inflight:false};
function drwStopPoll(){ if(DRW.poll){ clearInterval(DRW.poll); DRW.poll=null; } drwStopTimers(); }
function drwStopTimers(){ if(DRW.batchTimer){ clearTimeout(DRW.batchTimer); DRW.batchTimer=null; } if(DRW.roundTimer){ clearInterval(DRW.roundTimer); DRW.roundTimer=null; } }
function drwSave(){ try{ localStorage.setItem('gq-draw',JSON.stringify({room:DRW.room,token:DRW.token})); }catch(e){} }
function drwLoad(){ var s=null; try{ s=JSON.parse(localStorage.getItem('gq-draw')||'null'); }catch(e){} DRW.room=(s&&s.room)||null; DRW.token=(s&&s.token)||null; }
function drwFetch(){
  roomPollSafe('/api/draw/state?room='+encodeURIComponent(DRW.room)+'&token='+encodeURIComponent(DRW.token||'')+'&since='+DRW.lastSeq,function(d,gone){
    if(gone){ DRW.room=null;DRW.token=null;drwSave();renderDraw();roomStatus('drawStatus','上次的房间已经过期了',true); return; }
    if(d) drwApply(d.state);
  });
}
function drwStartPoll(){
  drwStopPoll();
  DRW.poll=setInterval(function(){
    if(S.view!=='draw'||document.hidden) return;
    drwFetch();
  },500);
}
function drwApply(st){
  DRW.view=st;
  // strokesLen is the server's authoritative count: if our seq counter ran ahead
  // (undo / a rejected stroke / a lost packet), pull it back before anything else
  if(typeof st.strokesLen==='number'&&st.strokesLen<DRW.lastSeq&&!DRW.cur){
    DRW.lastSeq=st.strokesLen; DRW.strokes.length=st.strokesLen; drwFullRedraw();
  }
  if(st.round!==DRW.round){ DRW.round=st.round; DRW.strokes=[]; DRW.lastSeq=0; DRW.cur=null; drwFullRedraw(); }
  if(st.clearSeq!==DRW.clearSeq){ DRW.clearSeq=st.clearSeq; DRW.strokes=[]; DRW.lastSeq=0; drwFullRedraw(); }
  var added=st.strokes||[];
  if(added.length){
    added.forEach(function(s){ DRW.strokes[s.seq-1]=s; });
    DRW.lastSeq=Math.max(DRW.lastSeq,DRW.strokes.length);
    for(var i=DRW.lastSeq-1;i>=0;i--){ if(!DRW.strokes[i]){ DRW.lastSeq=i; break; } }
    drwFullRedraw();
  }
  // A-03:feed 用尾部指纹——feed 封顶 30 条后 length 永不变,新猜测集体隐身
  var feedTail=st.feed&&st.feed.length?st.feed.length+'|'+(st.feed[st.feed.length-1].name||'')+'|'+(st.feed[st.feed.length-1].text||''):'';
  var key=JSON.stringify([st.status,st.phase,st.round,st.players,st.painterName,feedTail,st.word,st.correctName,st.log.length,st.you&&st.you.done,st.react]);
  if(key!==DRW.key){
    DRW.key=key;
    var host=$('drawPanel');
    restoreFocusAfter(host||document.body, drwRenderShell);
  }
  drwUpdateTimer();
  // 结算弹分：phase 变 reveal 时按 myGain 弹一次（DRW.booted 去重），再 passBoot 拉最新积分。
  // myGain 是服务端按 token 记的本轮得分，前端不自己算分。
  if(st.phase==='reveal'&&S.PASS&&!DRW.booted){ DRW.booted=true; toastGrant(st.myGain,'你画我猜',st.myHardship); passBoot();
    // 拍板口 15：亮词瞬间画师截一份作品快照存进房间，本轮/终局屏都能看
    if(st.you&&st.you.isPainter&&!DRW.artSent){
      var cv=$('dCanvas');
      if(cv){
        DRW.artSent=true;
        try{
          apiPost('/api/draw/art',{room:DRW.room,token:DRW.token,round:st.round,
            img:cv.toDataURL('image/jpeg',0.7)}).catch(function(){});
        }catch(e){}
      }
    }
  }
  if(st.phase!=='reveal') DRW.artSent=false;
}
// 坐标一律用 0–1000 的归一化整数（drwPointer），渲染时再乘回像素：
// 同一份 strokes 在任意窗口宽度、任意人屏幕上都能对上，服务端也不必知道画布多大。
function drwSetupCanvas(){
  var cv=$('dCanvas'); if(!cv) return;
  var w=cv.parentNode.clientWidth, h=Math.round(w*0.72);
  var dpr=window.devicePixelRatio||1;
  cv.style.width=w+'px'; cv.style.height=h+'px';
  cv.width=Math.round(w*dpr); cv.height=Math.round(h*dpr);
  DRW.cv=cv; DRW.cw=w; DRW.ch=h;
  DRW.ctx=cv.getContext('2d');
  DRW.ctx.setTransform(dpr,0,0,dpr,0,0);
  drwFullRedraw();
}
function drwFullRedraw(){
  var ctx=DRW.ctx; if(!ctx) return;
  ctx.clearRect(0,0,DRW.cw,DRW.ch);
  DRW.strokes.forEach(function(s){ if(s) drwStrokePath(s); });
  if(DRW.cur) drwStrokePath(DRW.cur);
}
function drwStrokePath(s){
  var ctx=DRW.ctx;
  ctx.strokeStyle=s.c; ctx.lineWidth=s.w*(DRW.cw/1000); ctx.lineCap='round'; ctx.lineJoin='round';
  if(s.points.length===1){
    var x=s.points[0][0]*DRW.cw/1000, y=s.points[0][1]*DRW.ch/1000;
    ctx.beginPath(); ctx.fillStyle=s.c;
    ctx.arc(x,y,Math.max(ctx.lineWidth/2,1.5),0,7); ctx.fill();
    return;
  }
  ctx.beginPath();
  s.points.forEach(function(pt,i){
    var x=pt[0]*DRW.cw/1000, y=pt[1]*DRW.ch/1000;
    if(i===0) ctx.moveTo(x,y); else ctx.lineTo(x,y);
  });
  ctx.stroke();
}
function drwPointer(e){
  var r=DRW.cv.getBoundingClientRect();
  return [Math.max(0,Math.min(1000,Math.round((e.clientX-r.left)/r.width*1000))),
          Math.max(0,Math.min(1000,Math.round((e.clientY-r.top)/r.height*1000)))];
}
function drwPostStroke(body,cb){
  // one stroke request in flight at a time: two rapid strokes must never race
  // the server (a gap in seq is silently ignored there) and undo/clear must
  // land in submission order
  DRW.q.push([body,cb]);
  drwPumpQ();
}
function drwPumpQ(){
  if(DRW.inflight||!DRW.q.length) return;
  DRW.inflight=true;
  var it=DRW.q.shift();
  roomPost('/api/draw/stroke',it[0],function(err,d){
    DRW.inflight=false;
    if(it[1]) it[1](err,d);
    drwPumpQ();
  });
}
function drwReconcile(len){
  // server said how many strokes it actually has: if we optimistically ran
  // ahead, walk it back and redraw
  if(typeof len==='number'&&len<DRW.lastSeq){
    DRW.lastSeq=len; DRW.strokes.length=len; drwFullRedraw();
  }
}
function drwBatch(){
  if(!DRW.cur) return;
  var cur=DRW.cur;
  // seq is assigned when the batch is enqueued: the queue is empty of other
  // strokes then, so DRW.lastSeq is fully settled and can never collide
  if(!cur.seq) cur.seq=DRW.lastSeq+1;
  drwPostStroke({room:DRW.room,token:DRW.token,kind:'add',seq:cur.seq,points:cur.points,c:cur.c,w:cur.w},function(err,d){
    if(!err&&d&&typeof d.len==='number'){
      if(cur.fin&&d.len>DRW.lastSeq) DRW.lastSeq=d.len; // finished stroke confirmed: adopt the server count
      else drwReconcile(d.len);
    }
  });
  if(DRW.batchTimer){ clearTimeout(DRW.batchTimer); DRW.batchTimer=null; }
}
function drwRenderShell(){
  var st=DRW.view, p=$('drawPanel');
  if(!st||!p) return;
  var host=$('drawGame');
  var keepText=$('dGuess')?$('dGuess').value:null;
  var keepWord=$('dWordIn')?$('dWordIn').value:null;   // A-03:画师打到一半的自定义词不许被重建抹掉
  var html=roomTopHtml('draw',st)
    +'<div class="g-turn" id="dTurn"></div>'
    +roomPlayersHtml(st.players,function(x){ return ''; });
  if(st.status!=='playing'){
    if(st.host&&st.status==='lobby') html+='<div class="g-actions" style="justify-content:flex-start;margin:14px 0"><button class="btn primary" data-dract="start">开局 →</button></div>';
    if(st.host&&st.status==='lobby'&&st.players.length<2) html+='<div class="hint" style="margin-bottom:14px">至少 2 人（1 画 1 猜）。</div>';
    if(st.phase==='reveal'||st.status==='over') html+='<div class="wcard"><b>词是「'+esc(st.word||'?')+'」</b><span class="wrole">'+esc(st.correctName?('被 '+st.correctName+' 猜中'):'没人猜中')+'</span></div>'
      +(st.art?'<div style="margin:10px 0"><img src="'+esc(st.art)+'" alt="本轮作品" style="max-width:100%;border:1px solid var(--line);border-radius:8px"><div class="hint">本轮作品 · 长按 / 右键保存</div></div>':'')
      +'<div class="g-actions" style="justify-content:flex-start;margin-bottom:14px"><button class="btn primary" data-dract="next">下一轮 →</button></div>';
  } else if(st.phase==='over'){
    var sgs=st.standings||[];
    html+='<div class="solo-result" style="text-align:left"><div class="tag">GAME OVER · 共 '+st.totalRounds+' 轮，每人一轮</div>'
      +sgs.map(function(s,i){ return '<div class="d-item"><b>'+(i+1)+'. '+esc(s.name)+'</b>'+s.score+' 分</div>'; }).join('')
      +(st.host?'<div class="g-actions" style="margin-top:14px;justify-content:flex-start"><button class="btn primary" data-dract="start">再来一局 →</button></div>':'<div class="hint" style="margin-top:10px;display:block">等房主开下一局</div>')
      +'</div>';
  } else {
    var reveal=st.phase==='reveal';
    var picking=st.phase==='picking';
    var isPainter=st.you&&st.you.isPainter;
    var iDone=st.you&&st.you.done;
    var roundTag=st.totalRounds?('第 '+st.round+' / '+st.totalRounds+' 轮'):'';
    html+='<div class="wcard" id="dWordCard"></div>';
    if(reveal){
      var rc=st.react||{up:0,down:0,mine:0,have:0,need:0};
      // 作品反应（2026-11-07 拍板）：聚合计数不公开谁点；点齐（未离开玩家）提前开下一轮，8s 兜底不变
      html+='<div class="g-actions" style="justify-content:flex-start;align-items:center;gap:10px;margin-bottom:14px;flex-wrap:wrap">'
        +'<button class="btn'+(rc.mine===1?' primary':'')+'" data-dract="react" data-v="1">👍 '+rc.up+'</button>'
        +'<button class="btn'+(rc.mine===-1?' primary':'')+'" data-dract="react" data-v="-1">👎 '+rc.down+'</button>'
        +(st.you?'<button class="btn primary" data-dract="next">下一轮 →</button>':'')
        +'<span class="hint">'+rc.have+'/'+rc.need+' 已表态 · 点齐提前开下一轮（8 秒兜底）</span></div>';
    }
    html+='<div class="dcanvas-wrap"><canvas id="dCanvas" class="dcanvas"></canvas></div>';
    if(isPainter&&st.phase==='draw'){
      html+='<div class="dtools">'
        +['#1F2933','#C0392B','#2E86D1','#27AE60','#F2B544'].map(function(c){
          return '<button class="dcolor'+(c===DRW.color?' on':'')+'" data-dcolor="'+c+'" style="background:'+c+'"></button>';
        }).join('')
        +'<span class="dword-hint">粗细</span>'
        +[3,6,12].map(function(w){ return '<button class="btn small'+(w===DRW.w?' primary':'')+'" data-dw="'+w+'">'+w+'</button>'; }).join('')
        +'<button class="btn small" data-dract="undo">撤销</button>'
        +'<button class="btn small" data-dract="clear">清空</button>'
        +'</div>';
    }
    html+='<div class="dfeed g-chat" id="dFeed"></div>'
      +(!isPainter&&st.phase==='draw'&&!iDone?'<div class="g-form-row" style="max-width:430px;margin-bottom:12px"><input id="dGuess" maxlength="30" placeholder="猜猜这是什么（30 字内）"><button class="btn primary" data-dract="guess">答</button></div>':'');
  }
  html+='<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-dract="exit">退出房间</button></div>';
  host.innerHTML=html;
  if(keepText!==null&&$('dGuess')) $('dGuess').value=keepText;
  if(keepWord!==null&&$('dWordIn')) $('dWordIn').value=keepWord;
  var cv=$('dCanvas');
  if(cv){
    drwSetupCanvas();
    if(st.you&&st.you.isPainter){
      cv.addEventListener('pointerdown',drwDown);
      cv.addEventListener('pointermove',drwMove);
      cv.addEventListener('pointerup',drwUp);
      cv.addEventListener('pointercancel',drwUp);
    }
    var card=$('dWordCard');
    if(card){
      if(st.phase==='picking'){
        if(isPainter){
          card.innerHTML='<b>'+(roundTag?roundTag+' · ':'')+'选个词来画</b><span class="wrole">词库三选一，或者自己输一个（16 字内）；60 秒不选就随机</span>'
            +'<div class="solo-diff" id="dCands">'+(st.candidates||[]).map(function(w){ return '<button class="btn" data-dword="'+esc(w)+'">'+esc(w)+'</button>'; }).join('')+'</div>'
            +'<div class="g-form-row" style="max-width:430px"><input id="dWordIn" maxlength="16" placeholder="或者自定义一个词（16 字内）"><button class="btn primary" id="dWordGo">就画这个 →</button></div>';
        } else {
          card.innerHTML='<b>你猜我画</b><span class="wrole">画师正在选词，稍等…</span>';
        }
      } else if(st.phase==='reveal'){
        card.innerHTML='<b>'+(roundTag?roundTag+' · ':'')+'词是「'+esc(st.word||'?')+'」</b><span class="wrole">'+(st.correctName?('被 '+esc(st.correctName)+' 率先猜中'+(st.hitCount>1?(' · 本轮 '+st.hitCount+' 人猜对'):'')):'这轮没人猜中')+'</span>';
      } else if(st.you&&st.you.isPainter){
        card.innerHTML='<b>'+esc(st.word||'?')+'</b><span class="wrole">'+(roundTag?roundTag+' · ':'')+'画出来，别写字母</span>';
      } else {
        card.innerHTML='<b>'+(roundTag?roundTag+' · ':'')+'你猜我画</b><span class="wrole">'+(st.wordLen?('这个词共 <b>'+st.wordLen+'</b> 个字 · '):'')+(iDone?'你已猜对（局内 +'+(st.hitCount<=3?[8,6,4][st.hitCount-1]:2)+'），等其他群友或等计时':'答案在下面输入，抢第一个（局内 +8）')+'</span>';
        if(!iDone&&st.wordLen){ var gi=$('dGuess'); if(gi) gi.placeholder='共 '+st.wordLen+' 个字，直接输'; }
      }
    }
  }
  drwBindShell();
  drwRenderFeed();
  drwUpdateTimer();
}
function drwBindShell(){
  Array.prototype.forEach.call(document.querySelectorAll('[data-dract]'),function(b){
    var act=b.getAttribute('data-dract');
    b.onclick=function(){
      if(act==='start'||act==='next'){ roomPost('/api/draw/'+act,{room:DRW.room,token:DRW.token},function(err,d){ if(err) roomStatus('drawStatus',err,true); else if(d.state) drwApply(d.state); }); }
      else if(act==='undo'){ drwPostStroke({room:DRW.room,token:DRW.token,kind:'undo'},function(err,d){ if(!err&&d) drwReconcile(d.len); }); }
      else if(act==='clear'){ drwPostStroke({room:DRW.room,token:DRW.token,kind:'clear'},function(err,d){ if(!err&&d) drwReconcile(d.len); }); }
      else if(act==='react'){ roomPost('/api/draw/react',{room:DRW.room,token:DRW.token,vote:parseInt(b.getAttribute('data-v'),10)},function(err,d){ if(err) roomStatus('drawStatus',err,true); else if(d.state) drwApply(d.state); }); }
      else if(act==='guess'){ drwGuess(); }
      else if(act==='exit'){ roomPost('/api/room/leave',{game:'draw',room:DRW.room,token:DRW.token},function(){}); DRW.room=null;DRW.token=null;drwSave();renderDraw(); }
    };
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-dcolor]'),function(b){
    b.onclick=function(){ DRW.color=b.getAttribute('data-dcolor');
      Array.prototype.forEach.call(document.querySelectorAll('[data-dcolor]'),function(x){ x.classList.toggle('on',x.getAttribute('data-dcolor')===DRW.color); }); };
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-dw]'),function(b){
    b.onclick=function(){ DRW.w=parseInt(b.getAttribute('data-dw'),10);
      Array.prototype.forEach.call(document.querySelectorAll('[data-dw]'),function(x){ x.classList.toggle('primary',parseInt(x.getAttribute('data-dw'),10)===DRW.w); }); };
  });
  var g=$('dGuess');
  if(g) g.addEventListener('keydown',function(e){ if(e.key==='Enter'){ e.preventDefault(); drwGuess(); } });
  var cands=$('dCands');
  if(cands) cands.onclick=function(e){
    var b=e.target.closest('[data-dword]');
    if(b) drwPick(b.getAttribute('data-dword'));
  };
  var wi=$('dWordIn');
  if(wi){
    $('dWordGo').onclick=function(){ drwPick(wi.value); };
    wi.addEventListener('keydown',function(e){ if(e.key==='Enter'){ e.preventDefault(); drwPick(wi.value); } });
  }
}
function drwPick(word){
  if(!word||!word.trim()){ roomStatus('drawStatus','词不能为空',true); return; }
  roomPost('/api/draw/word',{room:DRW.room,token:DRW.token,word:word},function(err,d){
    if(err){ roomStatus('drawStatus',err,true); return; }
    if(d.state) drwApply(d.state);
  });
}
function drwDown(e){
  if(!DRW.view||!DRW.view.you||!DRW.view.you.isPainter||DRW.cur) return;
  e.preventDefault();
  DRW.cv.setPointerCapture(e.pointerId);
  DRW.cur={seq:0,fin:false,points:[drwPointer(e)],c:DRW.color,w:DRW.w};
  DRW.batchTimer=setTimeout(drwBatch,250);
}
function drwMove(e){
  if(!DRW.cur) return;
  e.preventDefault();
  var pt=drwPointer(e), last=DRW.cur.points[DRW.cur.points.length-1];
  if(Math.abs(pt[0]-last[0])+Math.abs(pt[1]-last[1])<4) return;
  DRW.cur.points.push(pt);
  drwStrokePath({points:[last,pt],c:DRW.cur.c,w:DRW.cur.w});
  if(!DRW.batchTimer) DRW.batchTimer=setTimeout(drwBatch,250);
}
function drwUp(e){
  if(!DRW.cur) return;
  DRW.cur.fin=true;
  drwBatch(); // fires (or queues) the final batch, which also locks in cur.seq
  if(DRW.cur.seq){
    DRW.strokes[DRW.cur.seq-1]=DRW.cur;
    DRW.lastSeq=Math.max(DRW.lastSeq,DRW.cur.seq); // optimistic; ack/poll reconcile
  }
  DRW.cur=null;
}
// 猜测原样交给服务端判定（词就在 state 里，本地比会泄题）；成功后再拉一次 state，
// 正确与否由服务端在 feed 条目上打 ok。
function drwGuess(){
  var g=$('dGuess'); if(!g) return;
  var t=g.value.trim();
  if(!t) return;
  roomPost('/api/draw/guess',{room:DRW.room,token:DRW.token,text:t},function(err,d){
    if(err){ roomStatus('drawStatus',err,true); return; }
    g.value='';
    drwFetch();
  });
}
function drwRenderFeed(){
  var st=DRW.view, el=$('dFeed'); if(!st||!el) return;
  var f=st.feed||[];
  el.innerHTML=f.length?f.map(function(m){
    return '<div class="g-bubble'+(m.ok?' ok':'')+'"><b>'+esc(m.n)+'</b>'+esc(m.t)+'</div>';
  }).join(''):'<div class="g-chat-empty">还没有人抢答</div>';
  el.scrollTop=el.scrollHeight;
}
function drwUpdateTimer(){
  var st=DRW.view, el=$('dTurn'); if(!st||!el) return;
  var txt;
  if(st.status==='lobby') txt='等房主开局';
  else if(st.phase==='draw'){
    var left=st.roundEndsAt?Math.max(0,Math.ceil((st.roundEndsAt-st.serverNow)/1000)):0;
    txt='第 '+st.round+' 轮 · '+esc(st.painterName)+' 在画 · 剩 '+left+' 秒';
  } else if(st.phase==='reveal') txt='第 '+st.round+' 轮结束，词亮了';
  else txt='';
  el.textContent=txt.replace(/<[^>]*>/g,'');
}
function renderDraw(){
  var p=$('drawPanel');
  drwLoad(); drwStopPoll(); DRW.key=''; DRW.round=0; DRW.strokes=[]; DRW.lastSeq=0; DRW.cur=null;
  var q=roomUrlCode('draw');
  if(!DRW.room){
    p.innerHTML=roomLobbyHtml({title:'你画我猜',pfx:'draw',
      sub:'2-8 人。每轮一人画（90 秒），其他人弹幕抢答：第一个猜中的和画的人都加分。词库在 data/draw_words.json，随时可以换成群里的梗。',
      urlCode:q, lb:{rows:'drawRows',title:'画猜段位榜',sub:'生涯猜中'}});
    $('drawCreate').onclick=drwCreate; $('drawJoin').onclick=drwJoin;
    if(q) $('drawCode').value=q;
    if(presetName()) $('drawName').value=presetName();
    loadLeaderboard('draw','drawRows',function(x){
      return '<div class="d-item"><b>'+hname(x.name,x.h)+'</b>猜中 '+x.guesses+' 次 · '+esc(x.tier)+'</div>';
    });
    return;
  }
  p.innerHTML='<div id="drawGame"></div><div class="composer-status" id="drawStatus"></div>';
  drwFetch();
  drwStartPoll();
}
function drwResize(){ if(S.view==='draw'&&DRW.cv){ drwSetupCanvas(); } }
function drwCreate(){
  var name=$('drawName').value.trim();
  if(!name){ roomStatus('drawStatus','先起个名',true); return; }
  roomPost('/api/draw/create',{name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('drawStatus',err,true); return; }
    DRW.room=d.room; DRW.token=d.token; drwSave(); renderDraw();
  });
}
function drwJoin(){
  var name=$('drawName').value.trim(), code=$('drawCode').value.trim();
  if(!name){ roomStatus('drawStatus','先起个名',true); return; }
  if(!/^\d{4}$/.test(code)){ roomStatus('drawStatus','房间号是 4 位数字',true); return; }
  roomPost('/api/draw/join',{room:code,name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('drawStatus',err,true); return; }
    DRW.room=d.room; DRW.token=d.token; drwSave(); renderDraw();
    if(d.spectator) roomStatus('drawStatus','局已经开了或人满了，你现在是观战位');
  });
}

// 小标题与实际内容不符（历史遗留）：这一段是首页的战报 / 积分榜 / 我的小档案 / 完整档案，
// 斗地主的渲染在 js/ddz.js，本文件只 import renderDdz/ddzFetch。
/* ---------- ddz 斗地主（牌型/流程全在服务端，前端只管选牌和贴状态） ---------- */
function fetchReports(){
  fetch('/api/reports').then(function(r){ return r.json(); }).then(function(d){
    var reps=d.reports||[], box=$('reportStrip');
    // 全站金色播报条挂在 body 上，不随视图切换消失；初始化与每次进首页都会刷新一次
    renderTicker(reps,function(){
      showView('home');
      var el=$('reportStrip');
      if(el) setTimeout(function(){ el.scrollIntoView({behavior:'smooth',block:'center'}); },120);
    });
    if(!box) return;
    var pin=reps.filter(function(x){ return x.pin; });          // 后端已按 ts 倒序
    var ordinary=reps.filter(function(x){ return !x.pin; });
    var html=(reps.length?'<div class="feed-head"><span class="tag">群内战报</span>'
      +(pin.length?'<span class="hint">'+pin.length+' 条铭牌播报置顶中</span>':'')+'</div>':'');
    html+=pin.map(function(x){
      var txt='<span class="feed-text'+(x.pid?' pub':'')+'"'+(x.pid?' data-pub="'+esc(x.pid)+'"':'')+'>'
        +'<span class="ach-pin-tag">✦ 置顶 · 剩 '+esc(x.days||7)+' 天</span>'+nameInText(x.txt,x.nm,x.h)+'</span>';
      return '<div class="feed-item ach-pinned"><span class="msg-no">'+esc(x.t)+'</span>'+txt+'</div>';
    }).join('');
    html+=ordinary.slice().reverse().map(function(x){
      var txt='<span class="feed-text'+(x.pid?' pub':'')+'"'+(x.pid?' data-pub="'+esc(x.pid)+'"':'')+'>'+nameInText(x.txt,x.nm,x.h)+'</span>';
      return '<div class="feed-item"><span class="msg-no">'+esc(x.t)+'</span>'+txt+'</div>';
    }).join('');
    box.innerHTML=html;
  }).catch(function(){});
}
function renderPtsBoard(){
  // 首页积分总榜：横向条形 + 自己所在位置，条长 = 积分 / 榜首
  var el=$('ptsBoard'); if(!el) return;
  el.innerHTML='<div class="feed-head"><span class="tag">积分排行榜</span>'
    +'<span class="hint">签到 / 玩游戏都能攒 · 点名字看档案</span></div>'
    +'<div id="ptsRows"><div class="hint">加载中…</div></div>';
  fetch('/api/leaderboard?board=pts').then(function(r){ return r.json(); }).then(function(d){
    var rows=d.rows||[], box=$('ptsRows'); if(!box) return;
    if(!rows.length){ box.innerHTML='<div class="empty">还没有数据，等着被写上第一批。</div>'; return; }
    var top=Math.max(1,rows[0].pts||1), myId=S.PASS&&S.PASS.id, myRank=-1, myPts=0;
    rows.forEach(function(x,i){ if(myId&&x.pid===myId){ myRank=i+1; myPts=x.pts||0; } });
    var html=rows.map(function(x,i){
      var w=Math.max(6,Math.round((x.pts||0)/top*100));
      var cls=i===0?' p1':(i===1?' p2':(i===2?' p3':''));
      var mine=!!(myId&&x.pid===myId);
      var nm=x.pid?'<span class="pub" data-pub="'+esc(x.pid)+'">'+hname(x.name,x.h)+'</span>':hname(x.name,x.h);
      return '<div class="pts-row'+(mine?' mine':'')+'" title="图鉴 '+(x.cards||0)+' / 46 张">'
        +'<span class="pts-rank">'+pad(i+1,2)+'</span>'
        +'<div class="pts-main"><div class="pts-line"><span class="pts-name">'+nm
        +(mine?'<i class="pts-you">你</i>':'')+'</span><b class="pts-val">'+fmt(x.pts||0)+'</b></div>'
        +'<div class="pts-track"><span class="pts-bar'+cls+'" style="width:'+w+'%"></span></div></div></div>';
    }).join('');
    if(myRank>0){
      html+='<div class="pts-me">你 · 第 '+myRank+' 名 · '
        +(myRank===1?'榜首稳住':('距榜首还差 '+fmt(Math.max(0,rows[0].pts-myPts))+' 分'))+'</div>';
    } else if(myId){
      html+='<div class="pts-me">你还没进前十 · 再攒 '+fmt(Math.max(1,rows[rows.length-1].pts+1))+' 分上榜</div>';
    } else {
      html+='<div class="pts-me dim">登录后这里会标出你的名次</div>';
    }
    box.innerHTML=html;
  }).catch(function(){ var b=$('ptsRows'); if(b) b.innerHTML='<div class="hint">榜单加载失败</div>'; });
}
/* 我的小档案：复用 /api/pass/profile，不新增接口 */
function renderMyCard(){
  var box=$('myCard'); if(!box) return;
  if(!S.PASS||!S.PASS.id){
    box.innerHTML='<div class="mycard-guest"><b>还没登录通行证</b>'
      +'<span>登录后积分、图鉴、段位都攒在你名下，换设备也不丢。</span>'
      +'<button class="btn small" id="myLogin">登录 / 注册 →</button></div>';
    var lb=$('myLogin'); if(lb) lb.onclick=openPassModal;
    return;
  }
  roomPost('/api/pass/profile',{pass:S.PASS.id,sig:S.PASS.sig},function(err,d){
    if(err){ box.innerHTML='<div class="hint">档案加载失败，刷新再试</div>'; return; }
    S.MY_COSMETICS=d.cosmetics||{};
    syncAch(d.ach);   // 新解锁成就揭幕（内部去重，首页/档案页两处挂点不会双炸）
    // 38 是 total 字段缺失时的历史兜底（真实值 = 服务端 STICKER_IDS 长度）；有效响应都带 total，
    // 别再往这里加新的硬编码。
    var total=d.total||38, have=d.owned||0;
    var pct=Math.max(0,Math.min(100,Math.round(have/total*100)));
    var ids=Object.keys(S.owned||{}).filter(function(k){ return S.STK[k]; });
    var avId=S.MY_COSMETICS.avatar;
    var st=(avId&&S.STK[avId])?S.STK[avId]:(ids.length?S.STK[ids[0]]:null);
    var av=st?'<img src="'+esc(st.file)+'" alt="">':esc((d.name||'群').slice(0,1));
    var t=d.tiers||{};
    // 用户要求首页小档案亮牌桌段位：斗地主/璃魂麻将排前，再补老牌位，最多 3 个
    var chips=[['斗地主',t.ddz],['璃魂麻将',t.mj],['五子棋',t.gomoku],['反应',t.rx],['翻牌',t.chimp]]
      .filter(function(q){ return q[1]; }).slice(0,3)
      .map(function(q){ return '<span class="mychip">'+esc(q[0])+' · '+esc(q[1])+'</span>'; }).join('');
    // 铭牌（稀有役）解锁数：有就亮一枚金 chip，NP_ACH 定义见 achSectionHtml 上方
    var npOn=(d.ach||[]).filter(function(a){ return a.unlocked&&NP_ACH.indexOf(a.id)>=0; }).length;
    // I-12 佩戴：戴了铭牌就直接亮名字（比「×N」有用），没戴才退回显示收藏数
    var wById={}; (d.ach||[]).forEach(function(a){ wById[a.id]=a; });
    var wNp=wById[S.MY_COSMETICS.nameplate], wBg=wById[S.MY_COSMETICS.badge];
    if(wNp) chips='<span class="mychip npchip worn">铭牌「'+esc(wNp.name)+'」</span>'+chips;
    else if(npOn) chips+='<span class="mychip npchip">铭牌 ×'+npOn+'</span>';
    if(wBg) chips+='<span class="mychip badgechip">成就「'+esc(wBg.name)+'」</span>';
    var achOn=(d.ach||[]).filter(function(a){ return a.unlocked; }).length;
    var achTotal=(d.ach||[]).length;
    var ring='<svg class="myring" viewBox="0 0 36 36" aria-hidden="true">'
      +'<circle cx="18" cy="18" r="15" fill="none" stroke="var(--line)" stroke-width="3"/>'
      +'<circle cx="18" cy="18" r="15" fill="none" stroke="var(--amber)" stroke-width="3"'
      +' pathLength="100" stroke-dasharray="'+pct+' 100" transform="rotate(-90 18 18)" stroke-linecap="round"/></svg>';
    // 关系型统计：三个大数字不动，新增的走一行小字（右侧栏窄，堆数字会挤坏排版）
    var GAME_CN={quiz:'群内小测',reaction:'反应速度',gacha:'抽卡',board:'留言板',gomoku:'五子棋',
      spy:'谁是卧底',draw:'你画我猜',duel:'手速对决',chimp:'数字翻牌',num:'验证码记忆',
      seq:'顺序记忆',mines:'扫雷',ddz:'斗地主',mj:'璃魂麻将',liar:'骗子酒馆',hb:'官方红包'};
    var so=d.social||{}, lk=d.luck||{};
    var l1='活跃 '+(so.activeDays||0)+' 天 · 留言 '+(so.msgCount||0)+' · 获赞 '+(so.likeGot||0);
    var l2=[];
    if(so.plays) l2.push('对局 '+so.plays+' 场'+(so.favGame?' · 最爱 '+(GAME_CN[so.favGame]||so.favGame):''));
    if(lk.index!=null) l2.push('欧气 '+lk.index);
    var socialHtml='<div class="mycard-extra">'+esc(l1)+(l2.length?'<br>'+esc(l2.join(' · ')):'')+'</div>';
    // 收益曲线提示：只在真开始衰减时出现——普通玩家 ≤150 分/天全程 100%，给他看废话反而像警告
    var cv=S.CURVE, curveTxt='';
    if(cv&&cv.rate===0) curveTxt='今天已赚 '+(cv.nominal|0)+' 分 · 后面每次只 +1';
    else if(cv&&cv.rate<1) curveTxt='今天已赚 '+(cv.nominal|0)+' 分 · 后面打 '+Math.round(cv.rate*10)+' 折';
    box.innerHTML='<div class="mycard">'
      +'<div class="mycard-top"><span class="mycard-av">'+av+'</span>'
      +'<div class="mycard-id"><div class="mycard-name">'+hname(d.name||'群友',d.honor)+'</div>'
      +'<div class="mycard-sub">'+(d.quizCard?'称号「'+esc(d.quizCard)+'」':'小测称号还没解锁')+'</div></div></div>'
      +'<div class="mycard-stats"><div class="myring-wrap">'+ring+'<span>'+pct+'%</span></div>'
      +'<div class="mycard-nums"><div class="mycard-num"><b>'+fmt(d.pts||0)+'</b><span>积分</span></div>'
      +'<div class="mycard-num"><b>'+have+'/'+total+'</b><span>图鉴</span></div>'
      +'<div class="mycard-num"><b>'+achOn+'/'+achTotal+'</b><span>成就</span></div></div></div>'
      +(chips?'<div class="mychips">'+chips+'</div>':'')
      +socialHtml
      +(curveTxt?'<div class="mycard-curve">'+curveTxt+'</div>':'')
      +'<button class="btn small" id="myProfileGo">看完整档案 →</button></div>';
    var go=$('myProfileGo'); if(go) go.onclick=function(){ showView('profile'); };
  });
}
/* 只开 30 天：进度条在 header（顶栏细条 + 「第 N / 30 天」胶囊），换色见 CSS .days-early/mid/late */
function renderProfile(){
  var p=$('profPanel');
  if(!S.PASS){ p.innerHTML='<div class="empty">通行证还没就绪，刷新一下再试。</div>'; return; }
  roomPost('/api/pass/profile',{pass:S.PASS.id,sig:S.PASS.sig},function(err,d){
    if(err){ p.innerHTML='<div class="err">'+esc(err)+'</div>'; return; }
    S.MY_COSMETICS=d.cosmetics||{};
    syncAch(d.ach);   // 直接打开档案页也能接住揭幕
    var st=d.st||{};
    var luckTxt=(d.luck&&d.luck.n>=10)?('欧气指数 '+d.luck.index+'（'+d.luck.n+' 抽 '+d.luck.ssr+' SSR）'):'抽满 10 次解锁非欧鉴定';
    var unlocked=d.ach.filter(function(a){ return a.unlocked; }).length;
    var avTxt=S.MY_COSMETICS.avatar
      ? ('头像 No.'+S.MY_COSMETICS.avatar+'（去图鉴页点贴纸可换）')
      : '头像还没选（图鉴页点已拥有的贴纸可设）';
    // I-12 佩戴位：铭牌 + 普通成就各一格；服务端只存 id，名字从本次 ach 列表里查
    var cos=S.MY_COSMETICS, byId={};
    d.ach.forEach(function(a){ byId[a.id]=a; });
    var npW=byId[cos.nameplate], bgW=byId[cos.badge];
    var wornTxt=(npW||bgW)
      ?('<div class="worn-row">'+(npW?'<span class="worn-np">铭牌「'+esc(npW.name)+'」</span>':'')
        +(bgW?'<span class="worn-badge">成就「'+esc(bgW.name)+'」</span>':'')+'</div>')
      :'<div class="worn-row hint">成就还没戴上 · 下面已解锁的格子上点「戴上」，铭牌和普通成就各能戴一个</div>';
    p.innerHTML='<div class="rc-label">个人战绩 / 通行证</div>'
      +'<div class="tm-title" style="margin:4px 0 2px"><span class="rc-dot"></span>'+hname(d.name,d.honor)+'</div>'
      +'<div class="tm-sub">积分 '+fmt(d.pts)+' · 图鉴 '+d.owned+'/'+d.total+(d.quizCard?' · 称号「'+esc(d.quizCard)+'」':'')+'</div>'
      +'<div class="tm-sub">'+esc(avTxt)+'</div>'
      +wornTxt
      +'<div class="rchips" style="margin:12px 0 16px">'
      +'<span class="rchip">五子棋段位 · '+esc(d.tiers.gomoku)+'</span>'
      +'<span class="rchip">手速段位 · '+esc(d.tiers.duel)+'</span>'
      +'<span class="rchip">卧底段位 · '+esc(d.tiers.spy)+'</span>'
      +'<span class="rchip">画猜段位 · '+esc(d.tiers.draw)+'</span>'
      +'<span class="rchip">反应段位 · '+esc(d.tiers.rx)+'</span>'
      +'<span class="rchip">翻牌段位 · '+esc(d.tiers.chimp)+'</span>'
      +'<span class="rchip">验证码段位 · '+esc(d.tiers.num)+'</span>'
      +'<span class="rchip">顺序段位 · '+esc(d.tiers.seq)+'</span>'
      +'<span class="rchip">扫雷段位 · '+esc(d.tiers.mines)+'</span>'
      +'<span class="rchip">斗地主段位 · '+esc(d.tiers.ddz)+'</span>'
      +'<span class="rchip">璃魂麻将段位 · '+esc(d.tiers.mj)+'</span>'
      +'<span class="rchip">'+esc(luckTxt)+'</span>'
      +'</div>'
      +'<div class="d-list stats">'
      +statRowsHtml(st)
      +'</div>'
      +'<div class="rc-label" style="margin:18px 0 10px">成就 / '+unlocked+' / '+d.ach.length+'</div>'
      +achSectionHtml(d.ach,true,cos)
      +'<div class="hint" style="margin-top:14px;display:block">统计从 2026-11-05 开始攒，之前的战绩不追溯。</div>';
  });
}

/* ---------- reaction ---------- */
function renderR(){
  var p=$('rPanel'), h='';
  var prog=R.round?'<span class="r-round">'+R.round+' / '+R_ROUNDS+'</span>':'';
  if(R.state==='idle'){
    var rxPrev=null;
    // gq-rx-progress={round,times}：只为「上次没交卷就走了」的提示，不算分、也不可作凭据。
    try{ rxPrev=JSON.parse(localStorage.getItem('gq-rx-progress')||'null'); }catch(e){}
    var prevTip=(rxPrev&&rxPrev.times&&rxPrev.times.length)?
      ('上回没提交就走了：测了 '+rxPrev.times.length+' 轮、平均 '+Math.round(rxPrev.times.reduce(function(a,b){return a+b;},0)/rxPrev.times.length)+' ms（没算分）。重测一轮新的吧'):
      ('连测 '+R_ROUNDS+' 轮取平均，变亮了再点 · 抢跑 '+R.fouls+' 次内不罚');
    h='<div class="r-kicker">click to start</div><div class="r-big">'+(R.void?'作废':'—')+'</div><div class="r-tip">'+(R.void?'抢跑超过 5 次，这次成绩作废，点一下从头再来':prevTip)+'</div>';
  }
  else if(R.state==='wait') h=prog+'<div class="r-kicker">round '+R.round+'/'+R_ROUNDS+'</div><div class="r-big">···</div><div class="r-tip">等绿灯，别急</div>';
  else if(R.state==='go') h=prog+'<div class="r-kicker">round '+R.round+'/'+R_ROUNDS+'</div><div class="r-big">点！</div><div class="r-tip">就是现在</div>';
  else if(R.state==='foul') h=prog+'<div class="r-kicker">foul '+R.fouls+'/5</div><div class="r-big">抢跑</div><div class="r-tip">点一下重测这一轮（累计 5 次后本次作废）</div>';
  else if(R.state==='round') h=prog+'<div class="r-kicker">round done</div><div class="r-big">'+R.last+'<span class="r-unit">ms</span></div><div class="r-tip">点一下开始第 '+(R.round+1)+' 轮</div>';
  else h='<div class="r-kicker">your average · '+R_ROUNDS+' rounds</div><div class="r-big">'+R.ms+'<span class="r-unit">ms</span></div><div class="r-tip">'+R.times.join(' · ')+' ms<br>给自己起个名，上榜</div>';
  p.innerHTML=h; p.className='rpanel is-'+R.state;
}
function rStart(){
  $('rForm').innerHTML='';
  apiPost('/api/reaction/start')
    .then(function(r){ return r.json(); }).then(function(d){
      R.token=d.token; R.state='wait'; renderR();
      R.timer=setTimeout(function(){ R.t0=performance.now(); R.state='go'; renderR(); },d.wait);
    }).catch(function(){ R.state='idle'; renderR(); });
}
function renderRForm(){
  var avg=rAvg(), best=R.times.length?Math.min.apply(null,R.times):0;
  $('rForm').innerHTML='<div class="r-form"><input id="rName" maxlength="16" placeholder="给这次成绩起个名（最多 16 字）">'
    +'<button class="btn primary" id="rSubmitAvg">平均 '+avg+' ms 上平均榜 →</button>'
    +'<button class="btn" id="rSubmitBest">最快单次 '+best+' ms 上单次榜 →</button>'
    +'<button class="btn" id="rAgain">重测</button></div>'
    +'<div class="composer-status" id="rStatus"></div>';
  $('rSubmitAvg').onclick=function(){ submitScore('avg'); };
  $('rSubmitBest').onclick=function(){ submitScore('best'); };
  $('rAgain').onclick=function(){ $('rForm').innerHTML=''; R.round=0; R.times=[]; R.fouls=0; R.void=false; R.done={}; R.round=1; rStart(); };
  if(S.PASS&&S.PASS.authed&&S.PASS.name) $('rName').value=S.PASS.name;
}
// 提交成绩：单次榜与平均榜共用同一个 token，各自只能交一次；服务端拿 start 时记下的绿灯时刻反查，
// 抢跑或伪造会被拒（速度下限：平均 50ms、单次 20ms）。
function submitScore(kind){
  var name=$('rName').value.trim();
  if(!name){ setStatus('rStatus','先起个名。','err'); return; }
  var ms=kind==='avg'?rAvg():Math.min.apply(null,R.times);
  apiPost('/api/reaction',{token:R.token,name:name,ms:ms,board:kind,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig})
    .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
    .then(function(res){
      if(!res.ok){ setStatus('rStatus',res.d.error||'没上成榜','err'); return; }
      renderBoards(res.d);
      loadLeaderboard('rx&span=week','lbWeekRows',function(x){
        return '<div class="d-item"><b>'+hname(x.name,x.h)+'</b>本周最快 '+x.ms+' ms</div>';
      });   // 拍板口 11:提交后立刻刷新本周榜
      R.done[kind]=true;
      var gain=res.d.ptsGain||0;
      if(gain){ ptsSet(res.d.pts); toastGrant(gain,'反应测试',res.d.hardship); }
      setStatus('rStatus','已上'+(kind==='avg'?'平均':'单次')+'榜 · 第 '+res.d.rank+' 名 · 该榜你的最快 '+res.d.best+' ms'+(gain?' · <b>+'+gain+' 分</b>':'')+(R.done.avg&&R.done.best?'':' · 另一个榜还能上'),'ok');
      var b=$(kind==='avg'?'rSubmitAvg':'rSubmitBest'); if(b) b.disabled=true;  // 只锁已上的榜，另一个保持可点
      // token 故意不清：同一轮成绩还要给另一个榜用，双榜都交完或重测时自然作废
    });
}
$('rPanel').onclick=function(){
  // 双击守卫：一次手势只算一下。否则「完成一轮」的双击会直接把下一轮开起来
  // （绿灯毫无准备地到来），idle 双击还会并发两个 /start
  var now=Date.now();
  if(now-(R._lastClick||0)<350) return;
  R._lastClick=now;
  if(R.state==='idle'){ R.void=false; R.fouls=0; R.times=[]; R.round=1;
    try{ localStorage.removeItem('gq-rx-progress'); }catch(e){}
    rStart(); }
  else if(R.state==='foul') rStart();              // 抢跑：重测本轮，轮数不进（5 次内不罚）
  else if(R.state==='round'){ R.round++; rStart(); } // 完成一轮，进下一轮
  else if(R.state==='wait'){
    clearTimeout(R.timer);
    R.fouls++;
    if(R.fouls>5){                                  // 超过 5 次：本次成绩作废，从头再来
      R.state='idle'; R.void=true; R.times=[]; R.round=0; R.token=null;
    } else { R.state='foul'; }
    renderR();
  }
  else if(R.state==='go'){
    R.last=Math.round(performance.now()-R.t0);
    R.times.push(R.last);
    try{ localStorage.setItem('gq-rx-progress',JSON.stringify({round:R.round,times:R.times})); }catch(e){}
    if(R.round>=R_ROUNDS){ R.ms=rAvg(); R.state='result'; renderR(); renderRForm(); }
    else { R.state='round'; renderR(); }
  }
};
function loadScores(){
  fetch('/api/scores').then(function(r){ return r.json(); }).then(renderBoards);
}
function renderLb(rows,totalEl,boxEl,emptyTxt){
  var box=$(boxEl); if(!box) return;
  $(totalEl).textContent=(rows.length||0)+' 人上榜';
  if(!rows.length){ box.innerHTML='<div class="empty">'+emptyTxt+'</div>'; return; }
  var best=rows[0].ms;
  box.innerHTML=rows.map(function(s,i){
    var w=Math.max(12,Math.round(best/s.ms*100));
    return '<div class="lb-row"><span class="lb-rank">'+pad(i+1,2)+'</span>'
      +'<span class="lb-name">'+hname(s.name,s.h)+'</span>'
      +'<span class="lb-track"><span class="lb-bar" style="width:'+w+'%"></span></span>'
      +'<span class="lb-ms">'+s.ms+'<small>ms</small></span></div>';
  }).join('');
}
// 两张榜的字段名不同：单次榜 scores、平均榜 scoresAvg，条长按「最快 / 本行」比例算。
function renderBoards(d){
  d=d||{};
  renderLb(d.scores||[],'lbTotal','lbRows','还没有人上榜，来当第一个。');
  renderLb(d.scoresAvg||[],'lbAvgTotal','lbAvgRows','平均榜还没有人，测满 5 轮来当第一个。');
}

/* ---------- boot ---------- */
// 关站倒计时：起点写死 2026-11-04，只影响顶栏展示，不做任何拦截。
function renderFoot(){
  var start=new Date('2026-11-04T00:00:00+08:00');
  var left=Math.max(0,30-Math.floor((Date.now()-start.getTime())/86400000));
  var used=Math.max(0,Math.min(30,30-left)), pct=Math.round(used/30*100);
  $('daysLeft2').textContent=left;
  var u=$('daysLeft'); if(u) u.textContent=left;
  var fill=$('daysStripFill');
  if(fill){
    fill.style.width=pct+'%';
    document.body.classList.remove('days-early','days-mid','days-late');
    document.body.classList.add(left<=7?'days-late':(left<=15?'days-mid':'days-early'));
  }
  var pill=$('daysPill'); if(pill) pill.title='服务器还剩 '+left+' 天 · '+pct+'% 已过，到期关站';
}
/* gjson（gate-aware json）第 2 步迁至 js/http.js */
// 展示数据可以重试；通行证与心跳独立启动
function loadHomeData(){
  $('bootError').hidden=true;
  return Promise.all(['data/questions.json','data/personalities.json','/api/state','/api/stickers'].map(function(url){
    return fetch(url).then(function(r){
      return gjson(r).then(function(d){
        if(!r.ok) throw new Error(d.error||'加载失败：'+url);
        return d;
      });
    });
  }).concat([fetch('data/trivia.json').then(gjson).catch(function(){ return []; })])).then(function(res){
    var stk={}, scores={};
    res[3].forEach(function(s){ stk[s.id]=s; });
    res[1].forEach(function(t){ scores[t.id]=0; });
    S.QS=res[0]; S.TYPES=res[1]; S.FEED=res[2].feed||[]; S.HIDDEN=res[2].hidden||[]; S.STICKERS=res[3]; S.TRIVIA=res[4]||[];
    /* 事实数字统一从数据源生成（DESIGN §11：禁止首页/封面/页头各写死一份）。
       首页 hero 与封面 quiz 的题数/贴纸数都吃这一份；封面通过 gq-data 事件取同一份值。 */
    var qcEl=$('qCount'), stkEl=$('stkCount');
    if(qcEl) qcEl.textContent=S.QS.length+' QUESTIONS';
    if(stkEl) stkEl.textContent=S.STICKERS.length+' STICKERS';
    try{
      window.GQ_COUNTS={questions:S.QS.length,stickers:S.STICKERS.length};
      document.dispatchEvent(new CustomEvent('gq-data',{detail:window.GQ_COUNTS}));
    }catch(e){}
    S.STK=stk; S.scores=scores;
    if(res[2].hb){ HB.info=res[2].hb; }
    renderNotices(res[2].notices, res[2].amIAdmin);   // 首屏先画一次，之后靠 10s 心跳更新
    if(S.POOLS) setPool(S.GPOOL);   // 图鉴表就绪后重画池预览（loadPools 先到时 STK 还是空的，预览会渲染成空串）
    loadOwned(); if(!quizResumeLocal()) quizHome(); renderR(); renderFoot(); renderDex(); renderRooms();
    if(S.view==='home') showView('home');
  }).catch(function(){
    $('bootError').innerHTML='首页内容没加载出来，稍后再试 <button class="btn small" id="bootRetry">重试</button>';
    $('bootError').hidden=false;
    $('bootRetry').onclick=loadHomeData;
  });
}
gInit();
showView(G.urlCode?'gomoku':(RINV_GAMES.filter(function(g){ return RINV[g]; })[0]||'home'));
initHomeTabs();   // 首页分区快捷条的当前分区高亮（只读 rect，不阻塞首屏）
window.addEventListener('resize',drwResize);
loadHomeData();
passBoot();
setInterval(hbLoop,10000);  // 全局心跳只注册一次，不随展示数据重试重复创建
/* 战报与铭牌全站播报独立于主数据链：其它接口抖动时不该连播报一起消失 */
fetchReports();
// 通行证初始化：每次页面加载一次，登录/注册成功后也会再调一次。
// 服务端回 {pass, sig, pts, owned, bonus, earn}：pass 是通行证 id，sig 是它的 HMAC 签名，
//   所有写接口靠 pass+sig 认人——sig 无过期、也不能单独吊销，等于身份本身。
// 本地把 S.PASS 存进 gq-pass 只为免登录续用；authed/name/uid 是本地字段，
//   只有服务端回的 pass 与本地同一个（same）时才敢沿用，否则说明换了个新通行证。
// 2026-11-08：已注册通行证（reg=true）的登录态、名字、账号以服务端 boot 回包为准——
//   本地 authed 丢了（换设备/清存储/旧格式）也能在刷新后恢复，不再永久显示游客。
// bonus=每日首访签到分（已进收益曲线），earn=今日名义累计+下一笔边际发放率，存进 S.CURVE。
function passBoot(){
  var p=null;
  try{ p=JSON.parse(localStorage.getItem('gq-pass')||'null'); }catch(e){}
  apiPost('/api/pass/boot',{pass:p&&p.id,sig:p&&p.sig})
    .then(function(r){ return r.json(); })
    .then(function(d){
      var same=(p&&p.id)===d.pass;
      var name=(same&&p.name)||false, uid=(same&&p.uid)||false;
      if(d.reg){ name=d.name||name; uid=d.uid||uid; }
      S.PASS={id:d.pass,sig:d.sig,name:name,uid:uid,
              authed:!!(d.reg||(same&&p.authed)),reg:!!d.reg};
      S.HONOR=d.honor||null;   // 后台授予的荣誉标识（颜色/前后缀/称号），只用于「自己的名字」
      syncHonor(S.PASS,S.HONOR);   // 本人首次见到 / 荣誉变了 → 主页弹一次揭幕卡（内部按签名去重）
      try{ localStorage.setItem('gq-pass',JSON.stringify(S.PASS)); }catch(e){}
      S.bootFailed=false;   // boot 成功：清自愈标记（hbLoop 见 false 不再重试）
      ptsSet(d.pts||0);
      S.CURVE=d.earn||null;   // 今日名义累计 + 下一档发放率，首页小档案那行提示吃它
      if(d.bonus) toastPts(d.bonus,'每日首访');
      if(d.owned){ S.owned={}; d.owned.forEach(function(id){ S.owned[id]=1; }); saveOwned(); renderDex(); }
      authChip();
      if(S.view==='home'){ renderMyCard(); renderPtsBoard(); }  // PASS 就绪后重画档案卡与「你」的名次
      hbLoop();  // 通行证就绪：立刻带上心跳拉一次红包情报和房间大厅
      if(S.view==='gomoku'&&G.urlCode) gAutoJoin(G.urlCode);  // 链接带房间号：自动进房
      autoRoomJoin();  // spy/draw/duel 邀请链接同款：boot 完自动进房
    })
    .catch(function(){
      // 2026-11-08 改（线上事故）：boot 挂了**不再把人打回游客**。旧写法把 S.PASS
      // 直接重置成匿名——服务端一抖（重启/部署/写盘故障），刷新一次掉一次登录。
      // pass+sig 本来就落在 localStorage、sig 无过期，沿用本地身份照常玩；
      // S.bootFailed 置位后 hbLoop（10s 一拍）自动重试 boot，服务端恢复的那一刻
      // 自动续上积分/图鉴同步（reg 用户的 name/uid 也会由服务端回包补齐）。
      // 只有本地本来就没有通行证才是真游客。
      S.bootFailed=true;
      if(p&&p.id){
        S.PASS=p;
        authChip();
      } else if(!S.PASS){
        S.PASS={id:null,sig:null,name:null,uid:null,authed:false};
        authChip();
      }
    });  // boot 挂了也要把顶栏按钮亮出来
}
function autoRoomJoin(){
  // 邀请链接：boot 完成后自动进房（一次性的 RINV 已被 gInit 清出地址栏）
  RINV_GAMES.some(function(g){
    if(RINV[g] && S.view===g){ roomAutoJoin(g, RINV[g]); delete RINV[g]; return true; }
    return false;
  });
}
/* 房间入口唯一实现（大厅行 renderRooms / 首页「正在玩」renderHomeResume 共用）：
   以前两处各写一份分支，导致「首页回桌」漏了 gomoku 的 gAutoJoin 专用路径——
   gomoku 房没有 players 字段，且必须先用 gLoadSession() 复用 gq-gomoku 的 token
   才能 force-resume 续坐；走 roomAutoJoin 会丢 token 落成观战位（P0 已修）。
   其它游戏仍走 roomAutoJoin（同样带各自 SESS token）。 */
function openRoom(game, code){
  if(game==='hb'){ showView('hb'); return; }
  showView(game);              // 先切视图：各游戏 *Load() 把 token 读回会话对象
  if(game==='gomoku'){ gAutoJoin(code); return; }
  roomAutoJoin(game, code);
}
function roomAutoJoin(game, code){
  var name=presetName()||('群友'+(10+Math.floor(Math.random()*90)));
  // SESS 取当前游戏的会话对象：showView 已经把面板渲染过一遍，*Load() 读出的
  // 暂离 token 就在里面。带着它请求，服务端才认得出「这是刚才离座的人回来了」
  // 并 force-resume 续坐（I-07）；不带 token 的旧写法会让人点了自己那桌却落成观战位。
  var SESS={spy:SPY,draw:DRW,duel:DUL,ddz:DDZ,mj:MJ,lianli:LL,liar:LIAR}[game];
  var map={
    spy:{ok:function(d){ SPY.room=d.room; SPY.token=d.token||null; spySave(); renderSpy(); }},
    draw:{ok:function(d){ DRW.room=d.room; DRW.token=d.token||null; drwSave(); renderDraw(); }},
    duel:{ok:function(d){ DUL.room=d.room; DUL.token=d.token||null; dulSave(); renderDuel(); }},
    ddz:{ok:function(d){ DDZ.room=d.room; DDZ.token=d.token||null; ddzSave(); renderDdz(); }},
    mj:{ok:function(d){ MJ.room=d.room; MJ.token=d.token||null; mjSave(); renderMj(); }},
    lianli:{ok:function(d){ LL.room=d.room; LL.token=d.token||null; lianliSave(); renderLianli(); }},
    liar:{ok:function(d){ LIAR.room=d.room; LIAR.token=d.token||null; liarSave(); renderLiar(); }}
  };
  /* 白名单守卫：不在 map 里的 game（含拼错、未来新增但没接线的游戏）直接拒绝，
     不去请求、也不调 map[game].ok（否则就是 ReferenceError 被误报成网络故障，I-30/I-32 同款）。
     错误写进该游戏自己的状态节点；节点不存在时 roomStatus 默认静默。 */
  if(!map[game]){
    roomStatus(game+'Status','这个玩法没有可加入的房间入口',true);
    console.warn('[roomAutoJoin] 未接入的房间玩法:',game);
    return;
  }
  roomPost('/api/'+game+'/join',
    {room:code,name:name,token:(SESS&&SESS.token)||'',pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},
    function(err,d){
    if(err){ roomStatus(game+'Status','自动进房失败：'+err,true); return; }
    map[game].ok(d);
    // 观战回包不带 token；能坐到位子才把暂离记录销掉（否则还留着「回到牌桌」的入口）
    if(d.spectator) roomStatus(game+'Status','局已经开了或人满了，你现在是观战位');
    else awayAbandon(game,d.room);
  });
}
function authChip(){
  var el=$('authChip'); if(!el) return;
  el.hidden=false;
  el.textContent=(S.PASS&&S.PASS.authed)?S.PASS.name:'游客 · 登录';
}
$('authChip').onclick=openPassModal;
function passSave(){ try{ localStorage.setItem('gq-pass',JSON.stringify(S.PASS)); }catch(e){} }
/* R1（2026-11-08）：匿名点「进对局/抽卡/抢红包」被服务端 403 needRegister 时，http.js
 * 会把原请求挂起并调 GQ_REG_GATE 弹注册框；注册完成（或关掉弹框）后 flush 一次，
 * http.js 用新通行证原地重发同一个请求 —— 这就是「注册后回到刚才想进的游戏」。
 * 服务端只认 registered_pass，这里不做任何前端自判。 */
var REG_WAITERS=[];
function flushRegWaiters(){
  var w=REG_WAITERS; REG_WAITERS=[];
  for(var i=0;i<w.length;i++){ try{ w[i](); }catch(e){} }
}
window.GQ_REG_GATE=function(hint){
  return new Promise(function(res){
    REG_WAITERS.push(res);
    openPassModal({register:true,hint:hint||'注册后才能开始'});
  });
};
window.GQ_PASSINFO=function(){ return S.PASS||null; };

function openPassModal(opt){
  var m=$('typeModal');
  opt=opt||{};
  if(S.PASS&&S.PASS.authed){
    m.innerHTML='<div class="tm-card"><button class="tm-close" id="pmClose">×</button>'
      +'<div class="rc-label">通行证 / 已登录</div>'
      +'<div class="tm-title"><span class="rc-dot"></span>'+hname(S.PASS.name||'',S.HONOR)+'</div>'
      +'<div class="tm-sub">ID：'+esc(S.PASS.uid||'')+' · 积分 '+fmt(S.PTS)+' · 图鉴 '+Object.keys(S.owned).length+' / '+S.STICKERS.length+' 张</div>'
      +'<div class="tm-foot">同一 ID 在别的浏览器登录，积分和图鉴都会跟过去。</div>'
      +'<div class="result-actions"><button class="btn" id="pmProfile">查看我的战绩</button><button class="btn" id="pmEdit">改名字 / 密码</button><button class="btn" id="pmLogout">退出登录（积分留在这台浏览器）</button></div></div>';
    m.hidden=false;
    $('pmClose').onclick=closeTypeDetail;
    $('pmProfile').onclick=function(){ closeTypeDetail(); showView('profile'); };
    $('pmEdit').onclick=openAccountModal;
    $('pmLogout').onclick=function(){
      S.PASS.authed=false; S.PASS.name=null; S.PASS.uid=null; passSave(); authChip();
      closeTypeDetail();
    };
    return;
  }
  var hint=opt.hint?esc(opt.hint):'不登录也能围观；进对局/抽卡/抢红包需要先注册。';
  m.innerHTML='<div class="tm-card"><button class="tm-close" id="pmClose">×</button>'
    +'<div class="rc-label">通行证 / 登录</div>'
    +'<div class="tm-title">登录或注册</div>'
    +'<div class="tm-sub">'+hint+'现有积分和图鉴会自动绑进账号，一点不丢；注册后自动回到刚才想玩的游戏。</div>'
      +'<div class="pm-form">'
      +'<input id="pmId" maxlength="16" placeholder="ID（英文/数字/下划线，3-16 位）" autocomplete="username">'
      +'<input id="pmPw" type="password" maxlength="64" placeholder="密码（至少 6 位）" autocomplete="current-password">'
      +'<input id="pmName" maxlength="16" placeholder="用户名（群里怎么称呼你，16 字内）" autocomplete="nickname" hidden>'
      +'<div class="pm-row"><button class="btn primary" id="pmGo">登录</button>'
      +'<button class="btn" id="pmToggle">没有账号？注册 →</button>'
      +'<button class="btn ghost" id="pmProfile">先看看我的战绩</button></div>'
      +'<div class="composer-status" id="pmStatus"></div></div>'
      +'<div class="tm-foot">密码只存哈希。ID 不区分大小写。忘密码没有自助找回，找站长。</div></div>';
  m.hidden=false;
  var reg=!!opt.register;   // R1：门禁触发时直接落在「注册」这一档，不用再点一次切换
  function syncReg(){
    $('pmName').hidden=!reg;
    $('pmGo').textContent=reg?'注册':'登录';
    $('pmToggle').textContent=reg?'已有账号？去登录 →':'没有账号？注册 →';
  }
  syncReg();
  $('pmClose').onclick=closeTypeDetail;
  $('pmProfile').onclick=function(){ closeTypeDetail(); showView('profile'); };
  $('pmToggle').onclick=function(){ reg=!reg; syncReg(); };
  $('pmGo').onclick=function(){
    var id=$('pmId').value.trim(), pw=$('pmPw').value, name=$('pmName').value.trim();
    var body={id:id,password:pw};
    // 注册时带上本机匿名通行证的 pass/sig（link=true）：服务端把现有积分/图鉴并进新账号，
    // 这就是「现有积分一点不丢」的实现点；不带也能注册，只是从零开始。
    if(reg){
      body.name=name;
      body.link=true;
      if(S.PASS){ body.pass=S.PASS.id; body.sig=S.PASS.sig; }
    }
    apiPost(reg?'/api/auth/register':'/api/auth/login',body)
      .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
      .then(function(res){
        if(!res.ok){ setStatus('pmStatus',res.d.error||'没成','err'); return; }
        S.PASS={id:res.d.pass,sig:res.d.sig,name:res.d.name,uid:res.d.id,authed:true,reg:true};
        passSave(); authChip(); closeTypeDetail();
        passBoot();
        setStatus('pmStatus','','ok');
      })
      .catch(function(){ setStatus('pmStatus','连不上了，稍后再试','err'); });
  };
}

/* 2026-11-14：账号资料自助修改（用户名 / 密码）。入口在通行证弹窗里，点进去是
 * 同一层弹窗换内容，不叠第二层（DESIGN §7.3）。ID 是登录键，不开放修改。
 * 名字改完服务端回传真名，前端立刻回写 + passBoot 对账；密码只换 salt/hash，
 * pass 不变，所以别的设备上的登录不会掉。 */
function openAccountModal(){
  var m=$('typeModal');
  if(!S.PASS||!S.PASS.authed){ openPassModal(); return; }
  m.innerHTML='<div class="tm-card"><button class="tm-close" id="amClose">×</button>'
    +'<div class="rc-label">通行证 / 修改资料</div>'
    +'<div class="tm-title">账号设置</div>'
    +'<div class="tm-sub">ID：'+esc(S.PASS.uid||'')+'（登录名，不能改）</div>'
    +'<div class="pm-form">'
    +'<label class="pm-lab" for="amName">用户名（群里怎么称呼你，最多 16 字）</label>'
    +'<input id="amName" maxlength="16" autocomplete="nickname" value="'+esc(S.PASS.name||'')+'">'
    +'<div class="pm-row"><button class="btn primary" id="amNameSave">保存名字</button></div>'
    +'<div class="composer-status" id="amNameStatus"></div>'
    +'</div>'
    +'<div class="pm-form">'
    +'<label class="pm-lab" for="amOld">当前密码</label>'
    +'<input id="amOld" type="password" maxlength="64" autocomplete="current-password">'
    +'<label class="pm-lab" for="amNew">新密码（至少 6 位）</label>'
    +'<input id="amNew" type="password" maxlength="64" autocomplete="new-password">'
    +'<label class="pm-lab" for="amNew2">再输一次新密码</label>'
    +'<input id="amNew2" type="password" maxlength="64" autocomplete="new-password">'
    +'<div class="pm-row"><button class="btn primary" id="amPwSave">保存密码</button>'
    +'<button class="btn ghost" id="amBack">返回通行证</button></div>'
    +'<div class="composer-status" id="amPwStatus"></div>'
    +'</div>'
    +'<div class="tm-foot">名字改完立刻生效（留言、战报的署名一起变）。改密码要验当前密码，新密码只存哈希，别的设备上的登录不会掉。</div></div>';
  m.hidden=false;
  function back(){ closeTypeDetail(); if($('authChip')) $('authChip').focus(); }
  $('amClose').onclick=back;
  // 「返回通行证」= 回上一层内容，不是关掉弹窗（文案得对得上行为）
  $('amBack').onclick=function(){ openPassModal(); };
  $('amName').focus();
  $('amName').onkeydown=function(e){ if(e.key==='Enter'){ e.preventDefault(); $('amNameSave').click(); } };

  $('amNameSave').onclick=function(){
    var btn=this, name=$('amName').value.trim();
    setStatus('amNameStatus','');
    if(!name){ setStatus('amNameStatus','名字不能为空','err'); $('amName').focus(); return; }
    if(name===(S.PASS.name||'')){ setStatus('amNameStatus','名字没变','ok'); return; }
    btn.disabled=true; btn.textContent='保存中…';
    apiPost('/api/auth/profile',{name:name,pass:S.PASS.id,sig:S.PASS.sig})
      .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
      .then(function(res){
        btn.disabled=false; btn.textContent='保存名字';
        if(!res.ok){ setStatus('amNameStatus',res.d.error||'没改成','err'); return; }
        S.PASS.name=res.d.name; passSave(); authChip();
        setStatus('amNameStatus','名字已改成「'+res.d.name+'」','ok');
        passBoot();   // 服务端是真相：顺带把积分/图鉴/账号身份重新对一遍
      })
      .catch(function(){
        btn.disabled=false; btn.textContent='保存名字';
        setStatus('amNameStatus','连不上了，稍后再试','err');
      });
  };

  $('amPwSave').onclick=function(){
    var btn=this, old=$('amOld').value, nw=$('amNew').value, nw2=$('amNew2').value;
    setStatus('amPwStatus','');
    if(!old){ setStatus('amPwStatus','先输当前密码','err'); $('amOld').focus(); return; }
    if(nw.length<6){ setStatus('amPwStatus','新密码至少 6 位','err'); $('amNew').focus(); return; }
    if(nw!==nw2){ setStatus('amPwStatus','两次新密码不一样','err'); $('amNew2').focus(); return; }
    btn.disabled=true; btn.textContent='保存中…';
    apiPost('/api/auth/password',{old:old,new:nw,pass:S.PASS.id,sig:S.PASS.sig})
      .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
      .then(function(res){
        btn.disabled=false; btn.textContent='保存密码';
        if(!res.ok){ setStatus('amPwStatus',res.d.error||'没改成','err'); return; }
        $('amOld').value=$('amNew').value=$('amNew2').value='';
        setStatus('amPwStatus','密码已更新，下次登录用新密码','ok');
        toast('密码已更新');
      })
      .catch(function(){
        btn.disabled=false; btn.textContent='保存密码';
        setStatus('amPwStatus','连不上了，稍后再试','err');
      });
  };
}

// 离页兜底用 sendBeacon：页面销毁后请求仍能发出，但它设不了自定义头，
// 所以服务端只按 body 里的 JSON 解析；这几个接口也不要求 pass/sig（只认局 token / 房间 token）。
function soloBeacon(path,obj){
  if(!navigator.sendBeacon) return;
  navigator.sendBeacon(path,new Blob([JSON.stringify(obj)],{type:'application/json'}));
}
function roomBeaconLeave(game,room,token){
  if(!room||!token||!navigator.sendBeacon) return;
  navigator.sendBeacon('/api/room/leave',
    new Blob([JSON.stringify({game:game,room:room,token:token,mode:'passive'})],{type:'application/json'}));
}
window.addEventListener('pagehide',function(){
  roomBeaconLeave('spy',SPY.room,SPY.token);
  roomBeaconLeave('duel',DUL.room,DUL.token);
  roomBeaconLeave('draw',DRW.room,DRW.token);
  roomBeaconLeave('ddz',DDZ.room,DDZ.token);
  roomBeaconLeave('liar',LIAR.room,LIAR.token);
  roomBeaconLeave('mj',MJ.room,MJ.token);
  roomBeaconLeave('lianli',LL.room,LL.token);
  // A-02:单人三件离页也补一记 end 收工结算——原来只有切视图才触发,
  // 手滑关页 = 打到 level 8 一分没有
  if(CH.tok){ soloBeacon('/api/chimp/end',{token:CH.tok}); }
  if(NM.tok){ soloBeacon('/api/num/end',{token:NM.tok}); }
  if(SQ.tok){ soloBeacon('/api/seq/end',{token:SQ.tok}); }
});

/* UI refresh 附加增强：不改既有业务流程 */
(function(){
  var n=document.querySelectorAll('.module').length, c=document.getElementById('modCount');
  if(c) c.textContent=n+' MODULES';
  var p=document.getElementById('rPanel');
  if(p){ p.setAttribute('role','button'); p.setAttribute('tabindex','0');
    p.setAttribute('aria-label','反应速度测试面板：按回车或空格操作');
    p.addEventListener('keydown',function(e){ if(e.key===' '||e.key==='Enter'){ e.preventDefault(); p.click(); } }); }
  var lastFocus=null;
  document.addEventListener('click',function(e){ if(e.target&&e.target.closest){ lastFocus=e.target.closest('button,[data-go],a')||e.target; } },true);
  ['typeModal','pubModal'].forEach(function(id){
    var m=document.getElementById(id); if(!m||!window.MutationObserver) return;
    new MutationObserver(function(){
      if(!m.hidden){ var b=m.querySelector('button'); if(b) b.focus(); }
      else if(lastFocus&&lastFocus.focus){ try{ lastFocus.focus(); }catch(err){} }
    }).observe(m,{attributes:true,attributeFilter:['hidden']});
  });
})();
