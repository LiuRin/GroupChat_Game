/* ddz.js — 斗地主前端（前端拆分步 5 第二个游戏）
 * 从 boot.js 逐字迁出（2026-11-06）：会话/轮询/渲染/绑定/开房进房。
 * 依赖：core.js（$/esc）、store.js（S）、room.js（房壳全套） */
/* 本文件最容易踩的坑：
   ① 轮询每 1000ms 用 host.innerHTML 整块重建牌桌——只写在 DOM 上的状态会丢，
      所以选中牌、底注都存在模块变量 DDZ.sel / DDZ.bet 里。
   ② 事件分两类：document 级点牌 / 拖选委托只在模块顶层注册一次；按钮的 onclick
      每次重建后由 ddzBindShell 重绑（直接赋值，重复执行安全）。 */
import { $, esc, toastGrant } from './core.js';
import { S } from './store.js';
import { roomPollSafe, roomPost, roomStatus, roomUrlCode, roomLobbyHtml, roomTopHtml,
         avImg, seatNameHtml, seatPubAttr, awaySave, awayClear, awayAbandon, awayBanner, awayBack, loadLeaderboard, presetName } from './room.js';

// view 是最近一次 /api/ddz/state 的原样 state（权威态）；room/token 是会话；
// sel 是本地选牌（渲染态，只影响高亮与按钮，出牌时随请求体上行）。
var DDZ={room:null,token:null,view:null,poll:null,key:'',sel:[]};
DDZ.bet=0;   // 拍板口：底注存模块变量，轮询重建不冲
var DDZ_TOUCH=false;  // I-13：手牌滚动手势进行中，推迟重绘防打断
var DDZ_DRAGSEL=false;  // I-16：PC 鼠标拖选进行中，同 I-13 挂起重绘（拖过 1 秒会撞上轮询整块重建）
var DDZ_RN=['3','4','5','6','7','8','9','10','J','Q','K','A','2'];
var DDZ_ST=['♠','♥','♣','♦'];
var DDZ_TYPE={single:'单张',pair:'对子',triple:'三张',triple1:'三带一',triple2:'三带对',
  straight:'顺子',pairseq:'连对',plane:'飞机',plane1:'飞机带小翼',plane2:'飞机带大翼',
  four2:'四带二',four2p:'四带两对',bomb:'炸弹',rocket:'王炸'};
// 停轮询的唯一入口：boot.js 的 showView 切走本视图时调，renderDdz 重进房间前也调，
// 防止两串 setInterval 叠着跑（重复请求 + 重复重建）。
function ddzStopPoll(){ if(DDZ.poll){ clearInterval(DDZ.poll); DDZ.poll=null; } }
// 会话落盘（localStorage 'gq-ddz'）：只存房号 + token。token 是座位的唯一凭据，
// 落盘后才能刷新页面继续坐着；换设备或清缓存就等于丢了座位。
function ddzSave(){ try{ localStorage.setItem('gq-ddz',JSON.stringify({room:DDZ.room,token:DDZ.token})); }catch(e){} }
function ddzLoad(){ var s=null; try{ s=JSON.parse(localStorage.getItem('gq-ddz')||'null'); }catch(e){} DDZ.room=(s&&s.room)||null; DDZ.token=(s&&s.token)||null; }
// 牌号是前后端共享编码：0–51 = 13 点数 × 4 花色（`c/4` 取点数下标、`c%4` 取花色），52 小王 / 53 大王。
// 点数表 DDZ_RN、花色表 DDZ_ST 必须和 gq/games/ddz.py 的 `card_value` 对齐，改编码要两边同改。
function ddzCardMeta(c){
  if(c===52||c===53) return {joker:true,big:c===53};
  var su=c%4; return {r:DDZ_RN[Math.floor(c/4)], s:DDZ_ST[su], red:(su===1||su===3)};
}
function ddzCardHtml(c,small,sel){
  var m=ddzCardMeta(c), cls='pcard'+(small?' sm':'')+(m.red||m.big?' red':'')+(sel?' sel':'');
  var rank=m.joker?'王':m.r, suit=m.joker?(m.big?'大':'小'):m.s;
  return '<span class="'+cls+'" data-card="'+c+'"><b>'+rank+'</b><i>'+suit+'</i></span>';
}
// 统一走 roomPollSafe：HTTP 404 = 房间被回收或过期，属于正常终态，不当网络错误重试。
function ddzFetch(){
  roomPollSafe('/api/ddz/state?room='+encodeURIComponent(DDZ.room)+'&token='+encodeURIComponent(DDZ.token||''),function(d,gone){
    if(gone){ DDZ.room=null;DDZ.token=null;ddzSave();awayClear('ddz');renderDdz();roomStatus('ddzStatus','上次的房间已经过期了',true); return; }
    if(d) ddzApply(d.state);
  });
}
// 1 秒一拍：叫分 15 秒、出牌 30 秒，慢一拍就会出现「已经超时、界面还写着能点」。
// 只在「本视图可见且标签页在前台」时真正发请求；切走屏由 boot.js showView 停表，这里再守一道。
function ddzStartPoll(){
  ddzStopPoll();
  DDZ.poll=setInterval(function(){
    if(S.view!=='ddz'||document.hidden) return;
    ddzFetch();
  },1000);
}
// apply 只做三件事：存权威 state、补一次性副作用（结算弹分）、修剪本地选牌；
// DOM 重建全交给 ddzRender。别在这里读 DOM——手势进行中会提前 return，此时只有数据在更新。
function ddzApply(st){
  DDZ.view=st;
  // 站内实到分（服务端算好随 over 下发）：只在进入 over 的那一拍弹一次
  if(st.phase==='over'){
    if(st.myGain!=null&&st.myGain!==0&&!DDZ.gainToasted){ DDZ.gainToasted=true; toastGrant(st.myGain,'斗地主',st.myHardship); }
  } else if(DDZ.gainToasted){ DDZ.gainToasted=false; }
  if(DDZ_TOUCH||DDZ_DRAGSEL) return;  // I-13 触摸滚动 / I-16 鼠标拖选进行中：只更新数据不重建 DOM，手势结束后下一拍跟上
  // 选牌跟随手牌修剪：出的牌/被代打的牌自动从选中集里掉出去
  var hand=(st.you&&st.you.hand)||[];
  DDZ.sel=DDZ.sel.filter(function(c){ return hand.indexOf(c)>=0; });
  ddzRender();
}
function ddzSeatChips(st){
  return st.players.map(function(p){
    var bits=[];
    if(p.isLandlord) bits.push('👑地主');
    if(st.phase==='bidding'&&p.bid!=null) bits.push(p.bid>0?('叫'+p.bid):'不叫');
    if(st.phase==='playing'||st.phase==='over') bits.push(p.ncards+' 张');
    return '<span class="rchip'+(p.left?' dead':(p.here?'':' off'))+'"'+seatPubAttr(p)+'">'
      +(p.here?'':'<i></i>')+avImg(p.av,p.name)+seatNameHtml(p)+(bits.length?'<b style="font-weight:600">· '+bits.join(' · ')+'</b>':'')+'</span>';
  }).join('');
}
/* ─── 牌桌 v2 展示件（2026-11-06 夜，与 mj.js 同一套视觉语言） ───
   仪表 / 对手牌背卡 / 行动条侧信息 / 台面下方战报；纯展示，零接口改动。 */
function ddzDashCell(k,v,cls){
  return '<div class="dash-cell"><div class="dash-k">'+k+'</div>'
    +'<div class="dash-v'+(cls?' '+cls:'')+'">'+v+'</div></div>';
}
function ddzCbacks(n){
  var k=Math.max(1,Math.min(8,Math.ceil((n||0)/2))), s='<div class="cbacks ddzbacks">';
  for(var i=0;i<k;i++) s+='<i></i>';
  return s+'</div>';
}
function ddzHeadHtml(st){
  var bottom=(st.bottom||[]).map(function(c){ return ddzCardHtml(c,true); }).join('');
  return '<div class="tbl-head"><span class="tbl-round">第 '+esc(String(st.gameNo||1))+' 局</span>'
    +'<div class="tbl-dash">'
    +ddzDashCell('地主',st.landlordName?esc(st.landlordName):'<em>叫分中</em>')
    +ddzDashCell('底牌',bottom||'—','tiles')
    +ddzDashCell('倍数','<em>×'+esc(String(st.mult||1))+'</em>','hot')
    +ddzDashCell('炸弹','<em>'+esc(String(st.bombCount||0))+'</em> 炸')
    +'</div></div>';
}
function ddzOppsHtml(st){
  var meName=(st.you&&st.you.name)||'';
  return '<div class="tbl-opps">'+st.players.map(function(p){
    var isMe=!!(meName&&p.name===meName), tags=[];
    if(p.isLandlord) tags.push('👑 地主');
    if(st.phase==='bidding'&&p.bid!=null) tags.push(p.bid>0?('叫 '+p.bid):'不叫');
    if(!tags.length) tags.push(isMe?'你':'农民');
    return '<div class="opp'+(isMe?' me':'')+'">'
      +'<div class="opp-head">'+avImg(p.av,p.name)+'<span class="opp-name">'+seatNameHtml(p)+'</span>'
      +'<span class="opp-tag'+(p.left?' off':'')+'">'+(p.left?'离线':(p.here?'在线':'暂离'))+'</span></div>'
      +'<div class="opp-sub">'+esc(tags.join(' · '))+' · '+(p.ncards||0)+' 张</div>'
      +ddzCbacks(p.ncards)+'</div>';
  }).join('')+'</div>';
}
function ddzActBar(inner,secs,note){
  return '<div class="tbl-actions"><div class="act-btns">'+inner+'</div>'
    +'<div class="act-side"><span class="act-timer">'+(secs!=null?secs+'s':'—')+'</span>'
    +'<span class="act-note">'+esc(note)+'</span></div></div>';
}
function tableLogHtml(log,title){
  var L=(log||[]).slice(-6).reverse();
  if(!L.length) return '';
  return '<div class="tbl-log"><div class="tbl-log-h">'+esc(title||'本局战报')+'</div>'
    +'<div class="tbl-log-grid">'+L.map(function(l){
      return '<div class="log-item"><span class="log-dot"></span><span>'+esc(l)+'</span></div>';
    }).join('')+'</div></div>';
}
// 剩余秒数用「服务端截止时刻 − 服务端当前时刻」算：两个数来自同一份 state，
// 本地时钟快慢不参与，所以不用像 mj 那样维护 skew。
function ddzTimerSec(st,ms){
  if(!ms) return null;
  return Math.max(0, Math.ceil((ms-st.serverNow)/1000));
}
/* 牌宽按可用宽度自适应：大屏放大、窄屏守住可点尺寸（与 mnCellPx / chimpFit 同思路，P9/R-23）。
   叠放总宽 = w + (n-1)*step，step ≈ w*0.73；反解 w = 可用宽 / (1+(n-1)*0.73)。
   角标字号 / 位置按牌宽同比缩放，避免牌放大了字还小小的。 */
function ddzFit(){
  var box=document.querySelector('.pcards'); if(!box) return;
  var n=0;
  Array.prototype.forEach.call(box.children,function(e){ if(e.classList&&e.classList.contains('pcard')) n++; });
  if(!n) return;
  var W=Math.max(240,box.clientWidth-10);
  var small=(innerWidth<=760);
  var lo=small?46:52;
  var hi=small?52:((innerWidth>=1600&&innerHeight>=900)?72:(innerWidth>=1200?64:58));
  var w=Math.min(hi,Math.max(lo,Math.round(W/(1+(n-1)*0.73))));
  box.style.setProperty('--ddzw',w+'px');
  box.style.setProperty('--ddzh',Math.round(w*1.42)+'px');
  box.style.setProperty('--ddzstep',-Math.round(w*0.27)+'px');
  box.style.setProperty('--ddzfs',Math.round(w*0.35)+'px');
  box.style.setProperty('--ddzsuit',Math.round(w*0.23)+'px');
  box.style.setProperty('--ddztop',Math.round(w*0.115)+'px');
  box.style.setProperty('--ddzleft',Math.round(w*0.135)+'px');
  box.style.setProperty('--ddzsuittop',Math.round(w*0.52)+'px');
}
window.addEventListener('resize',ddzFit);
// render 只吃 DDZ.view（上一次 apply 的权威态）和本地 DDZ.sel / DDZ.bet，本身不发请求；
// 所有行动都是「先 roomPost 上行，回调拿到新 state 再 apply」，单向下行。
function ddzRender(){
  var st=DDZ.view, p=$('ddzPanel');
  if(!st||!p) return;
  var host=$('ddzGame');
  // I-13：整块重建会重置 .pcards 横滚位置——重建前存、重建后回写
  var prevPc=host.querySelector('.pcards'), prevScroll=prevPc?prevPc.scrollLeft:0;
  // 首帧就把「轮到谁」拼进 HTML。原实现在 host.innerHTML 赋值之前写
  // $('dTurn').innerHTML，刷新 / 中途进房时节点尚不存在 → TypeError → 整桌空白。
  var inGame=(st.status==='playing'&&st.phase!=='over');
  var bidding=inGame&&st.phase==='bidding';
  // you 缺席 = 观战位：没有手牌也没有行动权，下面所有按钮都天然不出现
  var myTurn=inGame&&!!(st.you&&st.you.isTurn);
  var secs=inGame?ddzTimerSec(st, bidding?st.bidEndsAt:st.turnEndsAt):null;
  var turnTxt=inGame
    ?('<b>'+esc(bidding?(st.bidTurnName||''):(st.turnName||''))+'</b> '+(bidding?'叫分中':'出牌中')
       +(secs!=null?(' · '+secs+'s'):''))
    :'';
  var html=roomTopHtml('ddz',st)
    +(st.bet?'<div class="hint" style="display:block;margin:4px 0 0">本局底注 <b>'+st.bet+'</b> 分 · 地主 1:1:2</div>':'')
    +(inGame?'<div class="tbl">'+ddzHeadHtml(st)+'<div class="tbl-turn">'+turnTxt+'</div>'
      +ddzOppsHtml(st)+'<div class="ddz-self">':'')
    +(inGame?'':'<div class="ddz-seatline">'+ddzSeatChips(st)+'</div>');
  if(st.status!=='playing'){
    if(st.host&&st.status==='lobby'){
      html+='<div class="g-actions" style="justify-content:flex-start;margin:14px 0;align-items:center;gap:10px;flex-wrap:wrap">'
        +'<label class="hint" style="display:inline">底注</label>'
        +'<div class="bet-stepper"><button class="bet-btn" data-bet="-10">−</button>'
        +'<span class="bet-val mono">'+(DDZ.bet||0)+'</span>'
        +'<button class="bet-btn" data-bet="10">+</button></div>'
        +'<span class="hint">0=纯玩 · 最低 10 · 最多可能输 2×底注</span>'
        +'<button class="btn primary" data-ddact="start">开局 →</button></div>';
      if(st.players.length<3) html+='<div class="hint" style="margin-bottom:14px">斗地主要 3 个人，还差 '+(3-st.players.length)+' 位。甩房号给群友。</div>';
    } else if(st.status==='lobby'){
      html+='<div class="hint" style="margin-bottom:14px">等房主开局（3 人齐了就能开）'+(st.bet?(' · 底注 <b>'+st.bet+'</b>'):' · 无积分纯玩')+'。</div>';
    }
    html+='<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-ddact="exit">退出房间</button></div>';
    host.innerHTML=html; ddzBindShell(); ddzFit(); return;
  }
  if(st.phase==='over'){
    // standings 由服务端算好：{name, role, score, chg, win}；chg 是站内积分增减（0 = 纯玩或未记分），前端只排版。
    var sgs=st.standings||[];
    html+='<div class="solo-result" style="text-align:left"><div class="tag">本局结束 · '+(st.spring?'春天！':'')+st.mult+' 倍'+(st.bet?(' · 底注 '+st.bet):'')+'</div>'
      +sgs.map(function(s){ var chg=s.chg?(' · <b>'+(s.chg>0?'+':'')+s.chg+' 分</b>'):'';
        return '<div class="d-item"><b>'+esc(s.name)+(s.role==='地主'?' 👑':'')+'</b>'
        +(s.win?'胜':'负')+' · 局内 '+s.score+' 分'+chg+'</div>'; }).join('')
      +(st.host?'<div class="g-actions" style="margin-top:14px;justify-content:flex-start;align-items:center;gap:10px;flex-wrap:wrap">'
        +'<label class="hint" style="display:inline">底注</label>'
        +'<div class="bet-stepper"><button class="bet-btn" data-bet="-10">−</button>'
        +'<span class="bet-val mono">'+(DDZ.bet||0)+'</span>'
        +'<button class="bet-btn" data-bet="10">+</button></div>'
        +'<button class="btn primary" data-ddact="start">再来一局 →</button></div>'
        :'<div class="hint" style="margin-top:10px;display:block">等房主开下一局</div>')
      +'</div>';
    html+='<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-ddact="exit">退出房间</button></div>';
    host.innerHTML=html; ddzBindShell(); ddzFit(); return;
  }
  if(bidding){
    html+='<div class="ddz-last">'+(st.bids&&st.bids.length?st.bids.map(function(b){
      return '<span class="rchip">'+esc(b.name)+' · '+(b.score>0?('叫'+b.score):'不叫')+'</span>'; }).join('')
      :'<span class="hint">还没人表态</span>')+'</div>';
    // 叫分必须看着手牌：同一副牌面渲染成只读，点不中、也不进 DDZ.sel（P2）
    html+='<div class="pcards pcards-ro">'+((st.you&&st.you.hand)||[]).map(function(c){
      return ddzCardHtml(c,false,false); }).join('')+'</div>'
      +'<div class="tbl-swipe">先看牌再叫分 · 手牌可左右滑动</div>';
    if(myTurn){
      var best=0; (st.bids||[]).forEach(function(b){ if(b.score>best) best=b.score; });
      // 主次：3 分主按钮、1/2 分普通、不叫退成 ghost（P2）
      var bidBtns='<button class="btn ghost small" data-ddbid="0">不叫</button>'
        +[1,2,3].map(function(n){ return '<button class="btn'+(n===3?' primary':'')+'" data-ddbid="'+n+'"'
          +((best>0&&n<=best)?' disabled':'')+'>'+n+' 分</button>'; }).join('');
      html+=ddzActBar(bidBtns,secs,best>0?('叫分阶段 · 不能超过已有的 '+best+' 分'):'叫分阶段 · 看牌再叫');
    } else {
      html+=ddzActBar('<span class="hint">等其他人叫分（15 秒不叫自动过）。</span>',secs,'叫分阶段 · 看牌再叫');
    }
  } else {
    var last=st.last;
    html+='<div class="ddz-last">'+(last
      ?('<span class="rchip">'+esc(last.name)+' · '+esc(DDZ_TYPE[last.type]||last.type)+'</span>'
        +(last.cards||[]).map(function(c){ return ddzCardHtml(c,true); }).join(''))
      :'<span class="hint">新一手，想怎么出就怎么出</span>')+'</div>';
    html+='<div class="pcards">'+((st.you&&st.you.hand)||[]).map(function(c){
      return ddzCardHtml(c,false,DDZ.sel.indexOf(c)>=0); }).join('')+'</div>'
      +'<div class="tbl-swipe">手牌可左右滑动 · 点牌选中，再按出牌</div>';
    if(myTurn){
      html+=ddzActBar(
        '<button class="btn primary" data-ddact="play"'+(DDZ.sel.length?'':' disabled')+'>出牌（'+DDZ.sel.length+' 张）</button>'
        +(last?'<button class="btn" data-ddact="pass">不出</button>':'')
        +(DDZ.sel.length?'<button class="btn ghost small" data-ddact="clearsel">重选</button>':''),
        secs,'出牌阶段 · 点牌选中');
    } else {
      html+=ddzActBar('<span class="hint">等 <b>'+esc(st.turnName||'')+'</b> 出牌。掉线超时有规则代打，不用干等。</span>',
        secs,'出牌阶段 · 等对手');
    }
  }
  html+=(inGame?'</div></div>':'')+tableLogHtml(st.log,'本局战报')
    +'<div class="g-actions" style="justify-content:flex-start;align-items:center;gap:12px">'
    +'<button class="btn ghost small" data-ddact="exit">暂离牌桌</button>'
    +'<span class="hint" style="font-size:12px">座位和手牌留着，回来接着打</span></div>';
  host.innerHTML=html;
  ddzBindShell(); ddzFit();
  // I-13：回写重建前的手牌横滚位置
  if(prevScroll>0){ var pc=host.querySelector('.pcards'); if(pc) pc.scrollLeft=prevScroll; }
}
// 每次 host.innerHTML 重建后都要重跑；这里一律用 onclick= 直接赋值（可重复执行），
// 而 document 级的点牌 / 拖选委托只在模块顶层注册一次，不要搬进来。
function ddzBindShell(){
  // I-13：手势护栏——触摸滚动期间推迟整块重绘（touchend/cancel 后下一拍自然跟上）
  var pc0=document.querySelector('.pcards');
  if(pc0){
    pc0.addEventListener('touchstart',function(){ DDZ_TOUCH=true; },{passive:true});
    pc0.addEventListener('touchend',function(){ DDZ_TOUCH=false; },{passive:true});
    pc0.addEventListener('touchcancel',function(){ DDZ_TOUCH=false; },{passive:true});
  }
  /* 底注步进器（拍板口）：值存 DDZ.bet 模块变量；与 mj 同构，修 e 未定义引用 */
  Array.prototype.forEach.call(document.querySelectorAll('.bet-stepper [data-bet]'),function(b){
    b.onclick=function(){
      var d=parseInt(b.getAttribute('data-bet'),10)||0;
      DDZ.bet=Math.max(0,(DDZ.bet||0)+d);
      var box=b.closest('.bet-stepper'), vEl=box?box.querySelector('.bet-val'):null;
      if(vEl) vEl.textContent=DDZ.bet;
    };
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-ddact]'),function(b){
    var act=b.getAttribute('data-ddact');
    b.onclick=function(){
      if(act==='start'){ var betVal=DDZ.bet||0;
        roomPost('/api/ddz/start',{room:DDZ.room,token:DDZ.token,bet:betVal>0?betVal:undefined},function(err,d){ if(err) roomStatus('ddzStatus',err,true); else if(d.state) ddzApply(d.state); }); }
      else if(act==='play'){ ddzPlayCards(); }
      else if(act==='pass'){ roomPost('/api/ddz/play',{room:DDZ.room,token:DDZ.token,cards:[]},function(err,d){ if(err) roomStatus('ddzStatus',err,true); else if(d.state) ddzApply(d.state); }); }
      else if(act==='clearsel'){ DDZ.sel=[]; ddzRender(); }
      else if(act==='exit'){
        var lv=DDZ.view||{}, live=(lv.status==='playing'&&lv.phase!=='over');
        if(live){
          /* 局中退出 = 暂离：passive 保住房主位，座位/手牌留在服务端，
             只清 room 不清 token；凭原 token 回来 force-resume 续坐（I-07）。 */
          roomPost('/api/room/leave',{game:'ddz',room:DDZ.room,token:DDZ.token,mode:'passive'},function(){});
          awaySave('ddz',DDZ.room,DDZ.token,(lv.you&&lv.you.name)||'');
          DDZ.room=null; DDZ.sel=[]; DDZ.view=null; ddzSave(); renderDdz();
          roomStatus('ddzStatus','已暂离，座位和手牌留着；上面点「回到牌桌」就能接着打');
        } else {
          roomPost('/api/room/leave',{game:'ddz',room:DDZ.room,token:DDZ.token},function(){});
          awayAbandon('ddz',DDZ.room);
          DDZ.room=null;DDZ.token=null;DDZ.sel=[];DDZ.view=null;ddzSave();renderDdz();
        }
      }
    };
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-ddbid]'),function(b){
    b.onclick=function(){
      roomPost('/api/ddz/bid',{room:DDZ.room,token:DDZ.token,score:parseInt(b.getAttribute('data-ddbid'),10)},function(err,d){
        if(err) roomStatus('ddzStatus',err,true); else if(d.state) ddzApply(d.state);
      });
    };
  });
}
// 点牌走全局委托而不是逐张绑定：手牌每秒重建，逐张 onclick 会在重建瞬间丢掉点击目标。
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  if(ddzSwallowClick(e)) return;
  var card=e.target.closest('.pcards:not(.pcards-ro) [data-card]');
  if(!card) return;
  var c=parseInt(card.getAttribute('data-card'),10);
  var i=DDZ.sel.indexOf(c);
  if(i>=0) DDZ.sel.splice(i,1); else DDZ.sel.push(c);
  card.classList.toggle('sel',i<0);
  ddzSelBtn();
});
/* I-16 · PC 鼠标拖选（拍板只做 PC，spike 见 docs/ISSUES.md 同条）
   收益点：手牌按牌值降序渲染、同点相邻、连点也相邻，所以顺子 / 连对 / 三条在屏幕上就是连续一段，
   一次拖完，原来一副顺子要挨点 5–8 次。
   只做鼠标：手机上 .pcards 横向拖动是滚动刚需（390 下 20 张要滚 389px，1366 溢出为 0），
   不抢这个手势——pointerType 不是 mouse 就完全不进这套，上面那条 click 委托在手机上一字未变。
   三条 spike 踩出来的口径：① 锚点在 pointerdown 就地刷状态（跨牌拖完的 click 落在容器上，命不到牌）；
   ② 鼠标这一次 click 必须吞掉，否则锚点被二次切换；③ 拖拽期间挂起重绘，防 1s 轮询整块重建掐断手势。 */
function ddzSelBtn(){
  var btn=document.querySelector('[data-ddact="play"]');
  /* 文字与禁用态必须同批更新：只改文字会出现「出牌（1 张）」却仍禁用的死按钮 */
  if(btn){ btn.textContent='出牌（'+DDZ.sel.length+' 张）'; btn.disabled=!DDZ.sel.length; }
}
var DDZ_DRAG={on:false,mode:false,last:null,box:null,sw:false};
function ddzCardAt(x,y){
  var els=document.elementsFromPoint?document.elementsFromPoint(x,y):null;
  if(!els) return null;
  for(var i=0;i<els.length;i++){
    var el=els[i];
    if(el.classList&&el.classList.contains('pcard')&&DDZ_DRAG.box&&DDZ_DRAG.box.contains(el)) return el;
  }
  return null;
}
function ddzSetCard(el,on){
  var c=parseInt(el.getAttribute('data-card'),10);
  if(isNaN(c)) return;
  var i=DDZ.sel.indexOf(c);
  if(on){ if(i<0){ DDZ.sel.push(c); el.classList.add('sel'); } }
  else if(i>=0){ DDZ.sel.splice(i,1); el.classList.remove('sel'); }
  ddzSelBtn();
}
document.addEventListener('pointerdown',function(e){
  if(e.pointerType!=='mouse'||e.button!==0) return;
  if(!e.target||!e.target.closest) return;
  var el=e.target.closest('.pcards:not(.pcards-ro) [data-card]');
  DDZ_DRAG.sw=false;
  if(!el) return;
  DDZ_DRAG.on=true; DDZ_DRAG.box=el.parentNode; DDZ_DRAG.last=el; DDZ_DRAG.sw=true;
  DDZ_DRAG.mode=!el.classList.contains('sel');
  DDZ_DRAGSEL=true;
  ddzSetCard(el,DDZ_DRAG.mode);
});
document.addEventListener('pointermove',function(e){
  if(!DDZ_DRAG.on) return;
  var el=ddzCardAt(e.clientX,e.clientY);
  if(!el||el===DDZ_DRAG.last) return;
  DDZ_DRAG.last=el;
  ddzSetCard(el,DDZ_DRAG.mode);
});
// 松手兜底挂在 window：鼠标移出牌区再松开也要解除「挂起重绘」，否则整桌会一直停在旧画面。
window.addEventListener('pointerup',function(){ DDZ_DRAG.on=false; DDZ_DRAGSEL=false; });
function ddzSwallowClick(e){
  if(!DDZ_DRAG.sw) return false;
  DDZ_DRAG.sw=false;
  return !!(e.target&&e.target.closest&&e.target.closest('.pcards [data-card]'));
}
// 只在服务端确认成功后清空选牌：出牌被拒（管不上 / 不是你的回合）时选择保留，玩家改牌不用重选。
function ddzPlayCards(){
  if(!DDZ.sel.length){ roomStatus('ddzStatus','先点牌再出',true); return; }
  roomPost('/api/ddz/play',{room:DDZ.room,token:DDZ.token,cards:DDZ.sel.slice().sort(function(a,b){ return a-b; })},function(err,d){
    if(err){ roomStatus('ddzStatus',err,true); return; }
    DDZ.sel=[];
    if(d.state) ddzApply(d.state);
  });
}
function ddzCreate(){
  var name=$('ddzName').value.trim();
  if(!name){ roomStatus('ddzStatus','先起个名',true); return; }
  roomPost('/api/ddz/create',{name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('ddzStatus',err,true); return; }
    DDZ.room=d.room; DDZ.token=d.token; DDZ.sel=[]; ddzSave();
    awayAbandon('ddz'); renderDdz();
  });
}
function ddzJoin(){
  var name=$('ddzName').value.trim(), code=$('ddzCode').value.trim();
  if(!name){ roomStatus('ddzStatus','先起个名',true); return; }
  if(!/^\d{4}$/.test(code)){ roomStatus('ddzStatus','房间号是 4 位数字',true); return; }
  roomPost('/api/ddz/join',{room:code,name:name,token:DDZ.token||'',pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('ddzStatus',err,true); return; }
    // 观战响应不带 token：旧代码写成 undefined 再存盘，token 就永久丢了（I-07）
    DDZ.room=d.room; DDZ.token=d.token||null; DDZ.sel=[]; ddzSave(); renderDdz();
    if(d.spectator) roomStatus('ddzStatus','局已经开了或人满了，你现在是观战位；之前暂离过可点「回到牌桌」');
    else awayAbandon('ddz',d.room);
  });
}
// 进房 / 回大厅的唯一入口（boot.js showView 与邀请自动进房都调它）：先重载会话、停旧轮询、
// 清本地选中，再按有无 room 分流；牌桌分支先同步拉一次 state 再起轮询，缩短首屏空窗。
function renderDdz(){
  var p=$('ddzPanel');
  ddzLoad(); ddzStopPoll(); DDZ.key=''; DDZ.sel=[];
  var q=roomUrlCode('ddz');
  if(!DDZ.room){
    p.innerHTML=roomLobbyHtml({title:'斗地主',pfx:'ddz',
      sub:'经典 3 人局：叫分抢地主，底牌明示，炸弹王炸翻倍，春天再翻。掉线的座位由确定性规则代打（能不出就不出、必出打最小单张），回来即接管。地主胜 +8、农民胜 +4，每天前 10 局记分。',
      urlCode:q, backHtml:awayBanner('ddz'),
      lb:{rows:'ddzRows',title:'斗地主段位榜',sub:'生涯胜场（地主+农民）'}});
    $('ddzCreate').onclick=ddzCreate; $('ddzJoin').onclick=ddzJoin;
    if($('ddzBack')) $('ddzBack').onclick=function(){
      awayBack('ddz','ddzStatus',function(r,t){ DDZ.room=r;DDZ.token=t;ddzSave(); },renderDdz);
    };
    if($('ddzGiveUp')) $('ddzGiveUp').onclick=function(){
      awayAbandon('ddz'); DDZ.token=null;ddzSave();renderDdz();
    };
    if(q) $('ddzCode').value=q;
    if(presetName()) $('ddzName').value=presetName();
    loadLeaderboard('ddz','ddzRows',function(x){
      return '<div class="d-item"><b>'+esc(x.name)+'</b>'+x.wins+' 胜 · '+esc(x.tier)+'</div>';
    });
    return;
  }
  // 报错条放牌桌前面：拼在 #ddzGame 之后时手机上报错在两屏开外，玩家以为点了没反应
  p.innerHTML='<div class="composer-status" id="ddzStatus"></div><div id="ddzGame"></div>';
  ddzFetch();
  ddzStartPoll();
}
/* ---------- mj 璃魂麻将（役种/点数在服务端走库，前端只管贴牌面和发行动） ---------- */
/* ---------- profile / leaderboards / reports ---------- */

/* ddzSave 也得出：boot.js 的大厅/邀请链接自动进房（roomAutoJoin）要落盘房号+token。
   拆分时只带了 renderDdz，ddzSave 留在本模块私有 → 引用它是 ReferenceError，
   再被 roomPost 的 .catch 吞成「连不上了」（I-32）。 */
export { DDZ, ddzStopPoll, ddzFetch, renderDdz, ddzSave };
