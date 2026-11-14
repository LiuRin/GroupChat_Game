/* mj.js — 璃魂麻将前端（前端拆分步 5 第一个拆出的游戏）
 * 从 boot.js 逐字迁出（2026-11-06）：会话/轮询/渲染/绑定/开房进房。
 * 依赖：core.js（$/esc）、store.js（S）、room.js（房壳全套） */
/* 本文件最容易踩的坑：
   ① 轮询 700ms 一拍、每次整块重建牌桌——只有 MJ.bet / MJ.sel / MJ.skew 这几个模块变量能跨拍存活。
   ② 秒数有两套算法：重建时 mjTimerSec 用「服务端 deadline − serverNow」，1s 心跳用
      MJ.skew 对齐后的本地时钟算。两条路必须给出同一个数，改一处要同时改另一处。 */
import { $, esc, toastGrant } from './core.js';
import { S } from './store.js';
import { roomPollSafe, roomPost, roomStatus, roomUrlCode, roomLobbyHtml, roomTopHtml,
         avImg, seatNameHtml, seatPubAttr, awaySave, awayClear, awayAbandon, awayBanner, awayBack, loadLeaderboard, presetName } from './room.js';

// view 是最近一次服务端 state（权威态）；sel 是本地选中的牌号（渲染态）；
// skew = serverNow − Date.now()，专供 1s 心跳把服务端毫秒戳换到本地时间轴。
// east = 大厅「东风战」勾选；ai = 「AI 补位」数量（0-3）：都随 700ms 轮询重建存活在模块变量里
var MJ={bet:0,east:false,ai:0,room:null,token:null,view:null,poll:null,key:'',sel:null,skew:0,
  waitsCache:null,waitsPend:false};  // 点选预判缓存 + 在途标记（防轮询重绘连发请求）
var MJ_TOUCH=false;  // I-13：手牌滚动手势进行中，推迟重绘防打断
var MJ_TICK=null;    // I-15b：行动倒计时 1s 心跳
/* I-15 专属样式（js 注入，不动 index.html 的 923 行 CSS）：同型高亮 + 倒计时警示脉动 */
// 只在模块首次执行时插一次（id 固定）；ES module 天然单次求值，重复 import 不会插第二份。
(function(){
  var s=document.createElement('style'); s.id='mj-extra-style';
  s.textContent='.mtile.kin{box-shadow:0 0 0 2px var(--amber) inset;}'
    +'.tbl-turn.mj-warn{color:var(--red);font-weight:600}'
    +'@media (prefers-reduced-motion:no-preference){.tbl-turn.mj-warn{animation:mjWarnPulse 1s ease-in-out infinite}}'
    +'@keyframes mjWarnPulse{50%{opacity:.5}}'
    /* 慢网兜底：牌图加载失败时，牌面直接显示中文名（只在失败时生效） */
    +'.mtile.mtile-noface{display:inline-flex;align-items:center;justify-content:center;'
    +'font-size:10px;line-height:1.05;color:#1F2933;text-align:center;padding:1px;'
    +'box-sizing:border-box;overflow:hidden;word-break:break-all}'
    +'.mtile.mtile-noface.hand{font-size:12px}'
    /* AI 补位座位徽章（2026-11-12）：名牌/结算名单里跟在人名后面 */
    +'.mj-ai{display:inline-block;font-style:normal;font-weight:600;font-size:10px;line-height:1;'
    +'padding:2px 6px;margin-left:4px;border:1px solid var(--hint,#9aa5b1);border-radius:9px;'
    +'color:var(--hint,#6b7684);vertical-align:1px;white-space:nowrap}';
  document.head.appendChild(s);
})();
var MJ_FILE=['Man1','Man2','Man3','Man4','Man5','Man6','Man7','Man8','Man9',
  'Pin1','Pin2','Pin3','Pin4','Pin5','Pin6','Pin7','Pin8','Pin9',
  'Sou1','Sou2','Sou3','Sou4','Sou5','Sou6','Sou7','Sou8','Sou9',
  'Ton','Nan','Shaa','Pei','Haku','Hatsu','Chun'];
var MJ_ZH={m:'万',p:'饼',s:'条'};
// 牌号编码与服务端 gq/games/mj.py 的 `t34()` 一致：`t>>2` 是 34 种牌型下标
// （0–8 万 / 9–17 饼 / 18–26 条 / 27–33 字牌），赤 5 是固定三张 16 / 52 / 88。
function mjFile(t){
  var red=(t===16||t===52||t===88), ty=t>>2;
  var base=MJ_FILE[ty];
  if(red) base=base.replace('5','5-Dora');
  return base+'.svg';
}
function mjTileName(t){
  var ty=t>>2, red=(t===16||t===52||t===88);
  var n=(ty<9)?(ty+1):(ty<18)?(ty-8):(ty<27)?(ty-17):['东','南','西','北','白','发','中'][ty-27];
  if(ty>26) return n;
  return n+(red?'0':MJ_ZH['mps'[Math.floor(ty/9)]]);
}
/* 慢网兜底：牌图加载失败时显示的中文牌名（五万 / 三筒 / 东 / 赤五万…） */
var MJ_BAD={};   /* 记住哪些牌图加载失败过，重绘时直接出文字，不再每轮重试 */
var MJ_CN_NUM=['一','二','三','四','五','六','七','八','九'];
var MJ_CN_SUIT=['万','筒','条'];
var MJ_CN_HONOR=['东','南','西','北','白','发','中'];
function mjTileZh(t,compact){
  var ty=t>>2, red=(t===16||t===52||t===88);
  if(ty>26) return MJ_CN_HONOR[ty-27]||'?';
  var suit=MJ_CN_SUIT[Math.floor(ty/9)]||'', n=MJ_CN_NUM[ty%9]||'?';
  if(compact){  /* 河牌小格放不下中文：数字+花色首字母（用户口径 万m 饼p 条s），赤牌 r 前缀 */
    return (red?'r':'')+((ty%9)+1)+'mps'[Math.floor(ty/9)];
  }
  return (red?'赤':'')+n+suit;
}
/* 进房就预热牌图：慢网下等开局再拉 37 张，首手牌全是空白 */
var MJ_PRELOADED=false;
function mjPreloadTiles(){
  if(MJ_PRELOADED) return; MJ_PRELOADED=true;
  var names=MJ_FILE.slice();
  ['Man5','Pin5','Sou5'].forEach(function(b){ names.push(b+'-Dora'); });
  names.forEach(function(n){ var im=new Image(); im.src='vendor/mahjong/'+n+'.svg'; });
}
/* 加载失败兜底：整块事件捕获（img 的 error 不冒泡），只在牌图上生效 */
document.addEventListener('error',function(e){
  var im=e.target;
  if(!im||im.tagName!=='IMG'||im.src.indexOf('vendor/mahjong/')<0) return;
  var host=im.parentNode&&im.parentNode.closest?im.parentNode.closest('.mtile'):null;
  if(!host||host.classList.contains('mtile-noface')) return;
  var t=+host.getAttribute('data-mtile');
  MJ_BAD[t]=1;
  im.parentNode.removeChild(im);
  host.classList.add('mtile-noface');
  host.textContent=mjTileZh(t);
},true);
function mjTile(t,cls,riichi){
  var bad=MJ_BAD[t];
  return '<span class="mtile '+(cls||'')+(riichi?' riichi':'')+(bad?' mtile-noface':'')+'" data-mtile="'+t+'">'
    +(bad?mjTileZh(t,(cls||'').indexOf('river')>=0):'<img src="vendor/mahjong/'+mjFile(t)+'" alt="">')+'</span>';
}
function mjMeldsHtml(list){
  if(!list||!list.length) return '';  /* P5：没有副露就别画一个空容器 */
  return '<div class="mmelds">'+(list||[]).map(function(m){
    return '<span class="mmeld">'+m.tiles.map(function(t){ return mjTile(t,'sm'); }).join('')+'</span>';
  }).join('')+'</div>';
}
// 停轮询顺带停 1s 心跳：两者生命周期绑在一起，只停一个会留个空转的计时器
// （boot.js showView 切走时只调这个函数）。
function mjStopPoll(){ if(MJ.poll){ clearInterval(MJ.poll); MJ.poll=null; } mjStopTick(); }
function mjStopTick(){ if(MJ_TICK){ clearInterval(MJ_TICK); MJ_TICK=null; } }
function mjStartTick(){
  mjStopTick();
  // I-15b：1s 心跳只更新秒数 span 与警示态，不整块重建（防 I-13 的滚动重置复发）
  MJ_TICK=setInterval(function(){
    if(document.hidden||S.view!=='mj') return;
    Array.prototype.forEach.call(document.querySelectorAll('#mjGame .mjsecs'),function(el){
      var dl=+el.getAttribute('data-dl');
      if(!dl) return;
      el.textContent=mjLiveSecs(dl)+'s';
      var tt=el.closest('.tbl-turn');
      if(tt) tt.classList.toggle('mj-warn',mjLiveSecs(dl)<=5&&mjLiveSecs(dl)>0);
    });
    mjTimeLine();  // 横屏时间线跟着倒计时收缩
  },1000);
}
// 心跳算秒数：截止时刻是服务端毫秒戳，先加 skew 换到本地时间轴，才能每 1s 自己递减。
function mjLiveSecs(dl){
  if(!dl) return null;
  return Math.max(0, Math.ceil((dl-(Date.now()+MJ.skew))/1000));
}
// 生成带 data-dl 的秒数 span：心跳靠这个属性回查截止时刻重算，删掉属性或改类名会让倒计时停摆。
function mjSecSpan(dl){
  var n=mjLiveSecs(dl);
  if(n==null) return '';
  return ' · <span class="mjsecs" data-dl="'+dl+'">'+n+'s</span>';
}
/* ─── 牌桌 v2 展示件（2026-11-06 夜） ───
   仪表把局况做成四格、对手区从文字 chip 换成牌背卡、战报做成卡片填下半屏。
   纯展示，零接口形状改动；牌尺寸变量写在 .tbl 上，手牌/河牌/宝牌一起缩放。 */
function mjDashCell(k,v,cls){
  return '<div class="dash-cell"><div class="dash-k">'+k+'</div>'
    +'<div class="dash-v'+(cls?' '+cls:'')+'">'+v+'</div></div>';
}
function mjCbacks(n){
  var k=Math.max(1,Math.min(7,Math.ceil((n||0)/3))), s='<div class="cbacks">';
  for(var i=0;i<k;i++) s+='<i></i>';
  return s+'</div>';
}
/* 皮肤命中判定（与 index.html 的双入口断点保持一致）：
   手机横屏矮视口 或 桌面宽屏。牌河 cap、河牌系数等都跟它走。 */
function mjSkin(){
  return (innerWidth>innerHeight&&innerHeight<=500)||innerWidth>=1024;
}
function mjRiverHtml(s,cap,slots,seat){
  var list=s.river||[], out='';
  /* 点选手牌后，河牌里同种牌预置 same 高亮（跨拍存活：MJ.sel 每次重建都在） */
  var selBase=MJ.sel!=null?(MJ.sel>>2):null;
  /* 鸣牌窗口：被碰/吃/杠的目标牌在弃牌者河里点亮（claim，杠黄）——
     不点亮的话「这轮在鸣谁打的那张」看不出来（2026-11-12 用户反馈） */
  var st=MJ.view||{}, claimIdx=-1;
  if(st.phase==='call'&&st.claimTile!=null&&st.claimFromSeat===seat){
    for(var k=list.length-1;k>=0;k--){ if(list[k]===st.claimTile){ claimIdx=k; break; } }
  }
  /* fresh = 全局最新的一张打牌（2026-11-12 用户拍板：不是每家河各自最新，
     是「这一轮」最新那张，让人知道现在出到哪儿了）。服务端下发 lastDiscard
     {seat,idx}；被鸣走/和牌后服务端清掉，不再亮。 */
  var ld=st.lastDiscard||null, freshIdx=(ld&&ld.seat===seat)?ld.idx:-1;
  if(!list.length){
    if(slots===false) return '';  /* 自己这一侧空河不画占位格：手牌才是焦点 */
    for(var i=0;i<4;i++) out+='<span class="river-slot"></span>';
  } else {
    var from=cap?Math.max(0,list.length-cap):0;
    out=list.slice(from).map(function(t,j){
      /* fresh = 全局最新一张（蓝青）；claim = 鸣牌目标（金），两者同时在一张上时
         CSS 靠后定义的 claim 赢 */
      return mjTile(t,'river'+(selBase!=null&&(t>>2)===selBase?' same':'')
          +(from+j===claimIdx?' claim':'')
          +(from+j===freshIdx?' fresh':''),
        (s.riverRiichi||[]).indexOf(from+j)>=0);
    }).join('');
  }
  return '<div class="opp-river">'+out+'</div>';
}
function mjOppHtml(s,i,mySeat){
  var tags=[];
  /* 谁行动谁的席位亮（2026-11-12 用户拍板，电脑/手机都生效）：服务端 st.turn=座位号 */
  var now=(MJ.view&&MJ.view.turn===i);
  if(s.wind) tags.push(esc(s.wind));
  if(s.isDealer) tags.push('亲家');
  if(s.riichi) tags.push('立直');
  return '<div class="opp'+(i===mySeat?' me':'')+(now?' now':'')+'">'
    +'<div class="opp-head">'+avImg(s.av,s.name)+'<span class="opp-name">'+seatNameHtml(s)+(s.ai?'<em class="mj-ai">AI</em>':'')+'</span>'
    +'<span class="opp-tag'+(s.left?' off':'')+'">'+(s.ai?'AI':(s.left?'离线':(s.here?'在线':'暂离')))+'</span></div>'
    +'<div class="opp-sub">'+(s.pts!=null?esc(String(s.pts))+' 点':'')
      +(tags.length?' · '+tags.join(' · '):'')+' · '+(s.nHand||0)+' 张</div>'
    +mjCbacks(s.nHand)+mjMeldsHtml(s.melds)+mjRiverHtml(s,mjSkin()?0:8,undefined,i)+'</div>';
}
function tableLogHtml(log,title){
  var L=(log||[]).slice(-6).reverse();
  if(!L.length) return '';
  return '<div class="tbl-log"><div class="tbl-log-h">'+esc(title||'本局战报')+'</div>'
    +'<div class="tbl-log-grid">'+L.map(function(l){
      return '<div class="log-item"><span class="log-dot"></span><span>'+esc(l)+'</span></div>';
    }).join('')+'</div></div>';
}
/* 麻将手牌按可用宽自适应：与 ddzFit() 同一套反解（P9/R-23）。
   目标牌区约占可用宽 88%，每张含 4px 左右 margin；手机夹在 38px 触控下限并保留横滚。 */
function mjFit(){
  var tbl=document.querySelector('#mjGame .tbl'); if(!tbl) return;
  var box=tbl.querySelector('.mhand'); if(!box) return;
  var n=0;
  Array.prototype.forEach.call(box.children,function(e){ if(e.classList&&e.classList.contains('mtile')) n++; });
  if(!n) return;
  var W=Math.max(240,box.clientWidth-12), small=(innerWidth<=760);
  var lo=small?38:44, hi=small?46:(innerWidth>=1500?68:(innerWidth>=1200?60:54));
  var w=Math.min(hi,Math.max(lo,Math.round(W*0.88/n)-4));
  /* 河牌/宝牌/副露小牌系数（2026-11-12 用户两轮拍板：1.5x 太大手机显示不全，
     定格 1.25x）：手机横屏 river 16→20 / sm 18→23；PC river 24→30 / sm 26→32。
     竖屏跟非横屏系数。 */
  var land=(innerWidth>innerHeight&&innerHeight<=500);
  tbl.style.setProperty('--mjw',w+'px');
  tbl.style.setProperty('--mjh',Math.round(w*1.36)+'px');
  tbl.style.setProperty('--mjrw',Math.round(w*(land?0.435:0.50))+'px');
  tbl.style.setProperty('--mjrh',Math.round(w*(land?0.60:0.68))+'px');
  tbl.style.setProperty('--mjsmw',Math.round(w*(land?0.49:0.54))+'px');
  tbl.style.setProperty('--mjsmh',Math.round(w*(land?0.65:0.75))+'px');
}
window.addEventListener('resize',mjFit);
function mjSave(){ try{ localStorage.setItem('gq-mj',JSON.stringify({room:MJ.room,token:MJ.token})); }catch(e){} }
function mjLoad(){ var s=null; try{ s=JSON.parse(localStorage.getItem('gq-mj')||'null'); }catch(e){} MJ.room=(s&&s.room)||null; MJ.token=(s&&s.token)||null; }
// 404 = 房间已被回收（正常终态）：清会话、清暂离记录、回大厅，不要当成网络错误重试。
function mjFetch(){
  roomPollSafe('/api/mj/state?room='+encodeURIComponent(MJ.room)+'&token='+encodeURIComponent(MJ.token||''),function(d,gone){
    if(gone){ MJ.room=null;MJ.token=null;mjSave();awayClear('mj');renderMj();roomStatus('mjStatus','上次的房间已经过期了',true); return; }
    if(d) mjApply(d.state);
  });
}
// 700ms 一拍：鸣牌（吃碰杠荣）的窗口只有几秒，比 ddz 的 1s 更需要及时性。
// 切走屏由 boot.js showView 停表，这里再守一道，避免隐藏标签页空转请求。
function mjStartPoll(){
  mjStopPoll();
  MJ.poll=setInterval(function(){
    if(S.view!=='mj'||document.hidden) return;
    mjFetch();
  },700);
}
// apply：存权威 state → 对齐时钟 → 一次性副作用（结算弹分）→ 手牌变了就让选中失效；
// DOM 全交给 mjRender。手势进行中提前 return，此时数据已更新，手势结束后下一拍补渲染。
function mjApply(st){
  MJ.view=st;
  // 顺位积分（服务端算好随 over 下发）：进入 over 弹一次，非 over 复位
  if(st.phase==='over'){
    if(st.myGain!=null&&st.myGain!==0&&!MJ.gainToasted){ MJ.gainToasted=true; toastGrant(st.myGain,'璃魂麻将',st.myHardship); }
  } else if(MJ.gainToasted){ MJ.gainToasted=false; }
  MJ.skew=st.serverNow-Date.now();  // I-15b：本地时钟对齐，供 1s tick 实时算剩余秒数
  if(MJ_TOUCH) return;  // I-13：手势进行中只更新数据不重建 DOM，touchend 后下一拍跟上
  // 自己的手牌变了就清空选中（被代打/自动变化时防误打）
  var hand=(st.you&&st.you.hand)||[];
  if(MJ.sel!=null&&hand.indexOf(MJ.sel)<0&&st.you&&st.you.drawn!==MJ.sel) MJ.sel=null;
  mjRender();
}
// 所有行动共用这一个上行入口：成功才清选中（失败保留，玩家不必重选），响应里的新 state 直接 apply。
function mjAct(body){
  roomPost('/api/mj/act',Object.assign({room:MJ.room,token:MJ.token},body||{}),function(err,d){
    if(err){ roomStatus('mjStatus',err,true); return; }
    MJ.sel=null;
    if(d.state) mjApply(d.state);
  });
}
function mjSeatLine(s){
  var bits=[];
  if(s.isDealer) bits.push('<span class="mdealer">亲家</span>');
  if(s.wind) bits.push(s.wind);
  if(s.riichi) bits.push('<span style="color:#C0392B">立直</span>');
  bits.push(s.pts+' 点');
  return '<span class="rchip'+(s.left?' dead':(s.here?'':' off'))+'"'+seatPubAttr(s)+'">'
    +(s.here?'':'<i></i>')+avImg(s.av,s.name)+seatNameHtml(s)+(s.ai?'<em class="mj-ai">AI</em>':'')
    +(bits.length?'<b style="font-weight:600">· '+bits.join(' · ')+'</b>':'')+'</span>';
}
// 重建时用的秒数：截止时刻与 serverNow 同为服务端毫秒戳，直接相减，不掺本地时钟。
function mjTimerSec(ms){
  var st=MJ.view;
  if(!st||!ms) return null;
  return Math.max(0, Math.ceil((ms-st.serverNow)/1000));
}
/* 底部倒计时条（2026-11-12 用户拍板：贴台面底边、牌/操作行下面）：
   .mj-timeline 挂在 .tbl 里，mjTimeLine() 每秒写 --time-left。鸣牌窗口用
   claimEndsAt/8s；出牌阶段用全局下发的 turnEndsAt/20s——那是「当前行动者」
   的真实剩余时间，非本轮也有读数；没有任何 deadline 时 0% = 自然隐形。
   ≤5s 挂 mj-time-warn 变红。总时长与 mj.py 的 DISCARD_SECS=20 / CLAIM_SECS=8
   对齐，改要跟着改。 */
function mjTimeLine(){
  var st=MJ.view;
  if(!st) return;
  var el=document.querySelector('#mjGame .mj-timeline');
  if(!el) return;
  /* 只显示「自己的」倒计时（2026-11-12 用户拍板）：
     我的出牌轮次 turnEndsAt/20s；有我能鸣的窗口 claimEndsAt/8s。其余隐形。 */
  var dl=null,total=0;
  if(st.phase==='call'&&st.claimEndsAt&&st.myClaims&&st.myClaims.length){ dl=st.claimEndsAt; total=8; }
  else if(st.phase==='discard'&&st.you&&st.you.isTurn&&st.you.turnEndsAt){ dl=st.you.turnEndsAt; total=20; }
  var left=dl?mjLiveSecs(dl):null;
  var pct=(left!=null&&total)?Math.max(0,Math.min(100,left/total*100)):0;
  el.style.setProperty('--time-left',pct+'%');
  el.classList.toggle('mj-time-warn',left!=null&&left<=5&&left>0);
}
// render 只读 MJ.view + 本地 MJ.sel，不发请求；大厅 / 终局 / 对局三分支各自整块重建。
// 观战（没有 you.seat）走单独分支：只画三家牌河与宝牌，不画手牌区。
function mjRender(){
  var st=MJ.view, p=$('mjPanel');
  if(!st||!p) return;
  var host=$('mjGame');
  // I-13：对局中整块重建会重置 .mhand 横滚位置——重建前存、重建后回写
  var prevMhand=host.querySelector('.mhand'), prevScroll=prevMhand?prevMhand.scrollLeft:0;
  if(!st.status||st.status==='lobby'){
    var html=roomTopHtml('mj',st)
      +'<div class="ddz-seatline">'+st.seats.map(mjSeatLine).join('')+'</div>';
    if(st.host){
      /* 设置卡 v2：分组标题 + 两列设置区 + 独立操作行（仅视觉，钩子 data-mjact/#mjEast/data-bet 全保留） */
      html+='<section class="mj-setup">'
        +'<p class="mj-setup__label">对局设置</p>'
        +'<div class="mj-setup__fields">'
        +'<div class="mj-field"><label>底注</label>'
        +'<div class="bet-stepper"><button type="button" class="bet-btn" data-bet="-5" aria-label="底注减 5">−</button><span class="bet-val mono">'+(MJ.bet||0)+'</span><button type="button" class="bet-btn" data-bet="5" aria-label="底注加 5">+</button></div>'
        +'<small class="mj-field__hint">0=纯玩 · 最低 5（5 的倍数；除不尽时四舍五入取整，尾数由头名找平，每人 ≤±0.5 分）</small></div>'
        +'<div class="mj-field"><label>东风战</label>'
        +'<label class="mj-toggle"><input type="checkbox" id="mjEast"'+(MJ.east?' checked':'')+'><span class="mj-toggle__track"></span><span class="mj-toggle__txt">只打 4 局收官</span></label>'
        +'<small class="mj-field__hint">关=半庄（8 局） · 开=东风战（4 局）</small></div>'
        +'<div class="mj-field"><label>AI 补位</label>'
        +'<div class="bet-stepper"><button type="button" class="bet-btn" data-ai="-1" aria-label="AI 补位减 1">−</button><span class="bet-val mono" id="mjAiVal">'+(MJ.ai||0)+'</span><button type="button" class="bet-btn" data-ai="1" aria-label="AI 补位加 1">+</button></div>'
        +'<small class="mj-field__hint">差几个座就补几个 AI（0-3，1 人也能凑桌）；有 AI 的局不设底注</small></div>'
        +'</div>'
        +'<div class="mj-setup__actions"><button class="btn primary" data-mjact="start">开局 →</button></div>'
        +'</section>';
      if(st.seats.length<4) html+='<p class="mj-wait">麻将要 4 个人，还差 '+(4-st.seats.length)+' 位。甩房号给群友，或在上面调「AI 补位」凑桌。</p>';
    } else {
      html+='<p class="mj-wait">等房主开局（4 人齐了就能开）'+(st.bet?(' · 底注 '+st.bet+' ') :' · 无积分纯玩 ')+'</p>';
    }
    html+='<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-mjact="exit">退出房间</button></div>';
    host.innerHTML=html; mjBind(); document.body.classList.remove('mj-live'); return;
  }
  if(st.phase==='over'){
    // standings 由服务端排好序：rank 名次、pts 终局点数、chg 站内积分增减（0 = 纯玩），前端只排版。
    var html2=roomTopHtml('mj',st)
      +'<div class="solo-result" style="text-align:left"><div class="tag">半庄终了 · '+esc(st.handLabel||'')+''+(st.bet?(' · 底注 '+st.bet):'')+'</div>'
      +st.standings.map(function(s){ var chg=s.chg?(' · <b>'+(s.chg>0?'+':'')+s.chg+' 分</b>'):'';
        return '<div class="d-item"><b>'+s.rank+'. '+esc(s.name)+'</b>'+(s.ai?'<em class="mj-ai">AI</em>':'')+s.pts+' 点'+chg+'</div>'; }).join('')
      +(st.host?'<section class="mj-setup" style="margin-top:14px">'
        +'<p class="mj-setup__label">下一局设置</p>'
        +'<div class="mj-setup__fields">'
        +'<div class="mj-field"><label>底注</label>'
        +'<div class="bet-stepper"><button type="button" class="bet-btn" data-bet="-5" aria-label="底注减 5">−</button><span class="bet-val mono">'+(MJ.bet||0)+'</span><button type="button" class="bet-btn" data-bet="5" aria-label="底注加 5">+</button></div>'
        +'<small class="mj-field__hint">0=纯玩 · 最低 5（5 的倍数；除不尽时四舍五入取整，尾数由头名找平，每人 ≤±0.5 分）</small></div>'
        +'<div class="mj-field"><label>AI 补位</label>'
        +'<div class="bet-stepper"><button type="button" class="bet-btn" data-ai="-1" aria-label="AI 补位减 1">−</button><span class="bet-val mono" id="mjAiVal">'+(MJ.ai||0)+'</span><button type="button" class="bet-btn" data-ai="1" aria-label="AI 补位加 1">+</button></div>'
        +'<small class="mj-field__hint">有人走了空出的座就补 AI（0-3）；有 AI 的局不设底注</small></div>'
        +'</div>'
        +'<div class="mj-setup__actions"><button class="btn primary" data-mjact="start">再来一局 →</button></div>'
        +'</section>'
        :'<p class="mj-wait" style="display:block;margin-top:10px">等房主开下一局</p>')
      +'</div>'
      +'<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-mjact="exit">退出房间</button></div>';
    host.innerHTML=html2; mjBind(); document.body.classList.remove('mj-live'); return;
  }
  // ---- 对局中：一张牌桌，首焦=「轮到谁」，次焦=「我该点哪张」（P2/P13） ----
  // turn 文本直接拼进 HTML，不再先查 DOM 再写：刷新 / 中途进房的首帧也能显示
  // 观战判定：只有占着座位的玩家才拿得到 you.seat / you.hand，mySeat==null 就是在看牌河。
  // 倒计时也分两条：自己的走 you.turnEndsAt，别人的走顶层 st.turnEndsAt（I-15b 全局下发）。
  var you=st.you||{}, mySeat=you.seat;
  var hasHand=(mySeat!=null&&you.hand);
  var secs=hasHand?mjTimerSec(you.turnEndsAt):null;
  // I-15a：同型高亮基准——选中牌的型（t>>2），手牌 + 刚摸的那张都标
  var kinBase=MJ.sel!=null?(MJ.sel>>2):null;
  // I-14①②：顶部文案按 phase 分语——call 窗口说「谁打出了什么在等鸣牌」，
  // 自己刚打完（指针停在这但 isTurn=false）不再显示矛盾的「等 你 行动」
  var turnTxt;
  if(st.phase==='call'&&st.claimFrom){
    // I-15b：鸣牌窗口秒数也走 live span，1s 递减
    turnTxt='<b>'+esc(st.claimFrom)+'</b> 打出 '+mjTileName(st.claimTile)+' · 等吃 / 碰 / 杠 / 荣'
      +mjSecSpan(st.claimEndsAt)+' 内';
  }else if(you.isTurn){
    turnTxt='<b>你</b> 行动中'+mjSecSpan(you.turnEndsAt)+(hasHand?'':'（观战位）');
  }else if(hasHand&&you.name&&st.turnName===you.name){
    turnTxt='你已打出牌，等其他人反应…';
  }else{
    // I-15b：非自己回合也显示行动者剩余秒数（discard 阶段 turnDeadline 全局有效）
    turnTxt='<b>'+esc(st.turnName||'')+'</b> 行动中'
      +(st.phase==='discard'?mjSecSpan(st.turnEndsAt):'')+(hasHand?'':'（观战位）');
  }
  var doraHtml=(st.dora||[]).map(function(t){ return mjTile(t,'sm'); }).join('');
  var mjDash='<div class="tbl-dash">'
    +mjDashCell('场风 · 本场',esc(st.handLabel||'—'))
    +mjDashCell('供托','<em>'+esc(String(st.kyoutaku||0))+'</em> 根')
    +mjDashCell('余牌','<em>'+esc(String(st.wallLeft||0))+'</em> 张')
    +mjDashCell('表宝牌',doraHtml||'—','tiles')+'</div>';
  var html=roomTopHtml('mj',st)
    +(st.bet?'<div class="hint" style="display:block;margin:4px 0 0">本局底注 <b>'+st.bet+'</b> 分 · 终局按（点数−25000)×底注÷25000 换算（除不尽四舍五入，尾数头名找平）</div>':'')
    +'<div class="tbl">'
    +'<div class="tbl-head"><span class="tbl-round">半庄 · 第 '+esc(String(st.gameNo||1))+' 局</span>'+mjDash+'</div>'
    +'<div class="tbl-turn'+((turnTxt.match(/data-dl="(\d+)"/)||[])[1]&&mjLiveSecs(+turnTxt.match(/data-dl="(\d+)"/)[1])<=5?' mj-warn':'')+'">'+turnTxt+'</div>'
    +'<div class="tbl-opps">';
  // 其他三家：等宽对手卡（头像 / 点数风位 / 牌背 / 副露 / 牌河），空河用占位格而非虚线大框
  st.seats.forEach(function(s,i){
    if(i===mySeat) return;
    html+=mjOppHtml(s,i,mySeat);
  });
  html+='</div>';
  if(hasHand){
    var me=st.seats[mySeat]||{};
    html+='<div class="mj-self'+(you.isTurn?' now':'')+'">'
      +'<div class="opp-head" style="margin-bottom:6px">'+avImg(me.av,me.name)
      /* 自席也标风（2026-11-12 用户反馈：不知道自己是东南西北哪一家） */
        +'<span class="opp-name">'+esc(you.name||me.name||'你')+'</span>'
        +'<span class="opp-tag">'+(you.wind?esc(you.wind)+' · ':'')+'自己'+(me.pts!=null?' · '+esc(String(me.pts))+' 点':'')+'</span></div>'
      +mjMeldsHtml(me.melds)
      +mjRiverHtml(me,0,false,mySeat)
      +'<div class="mhand">'+you.hand.map(function(t){
        /* sel 必须走 cls（第三参是 riichi 标记）：否则 700ms 重建后选中态丢失、
           还会被误画上立直红框——「点牌浮起又缩回去」的根因（2026-11-12） */
        return mjTile(t,'hand'+(you.isTurn?'':' lock')+(kinBase!=null&&(t>>2)===kinBase?' kin':'')
          +(MJ.sel===t?' sel':''));
      }).join('')
      +(you.drawn!=null?mjTile(you.drawn,'hand drawn'+(you.isTurn?'':' lock')+(kinBase!=null&&(you.drawn>>2)===kinBase?' kin':'')
          +(MJ.sel===you.drawn?' sel':'')):'')
      +'</div>'
      +'<div class="tbl-swipe">手牌可左右滑动 · 点一张再打</div>';
    // 行动条：主操作排最前，说明独占一行（P2/P3）
    var bar='';
    var o=you.opts||{};
    if(st.phase==='call'&&st.myClaims){
      var claims=st.myClaims||[];
      if(claims.indexOf('ron')>=0) bar+='<button class="btn primary" data-mjcall="ron">荣和 →</button>';
      if(claims.indexOf('kan')>=0) bar+='<button class="btn" data-mjcall="kan">杠</button>';
      if(claims.indexOf('pon')>=0) bar+='<button class="btn" data-mjcall="pon">碰</button>';
      if(claims.indexOf('chi')>=0) bar+='<button class="btn" data-mjcall="chi">吃</button>';
      bar+='<button class="btn ghost small" data-mjcall="pass">过</button>';
      var csecs=mjTimerSec(st.claimEndsAt);
      bar+='<span class="hint">'+esc(st.claimFrom||'')+' 打出 '+mjTileName(st.claimTile)+' · '+(csecs!=null?csecs+'s':'')+' 内决定</span>';
      } else if(you.isTurn){
        var selName=MJ.sel!=null?mjTileName(MJ.sel):null;
        /* 点选预判行（2026-11-12 用户拍板）：未听牌时选中一张 → 打这张听什么/还差几向。
           2026-11-12 加固：预判只在自己回合受理（后端也卡了），缓存必须过
           mjPredFresh 手牌核对——提前选的牌轮到自己后自动补取，不吃残留缓存 */
        var cFresh=MJ.waitsCache&&MJ.waitsCache.tile===MJ.sel
          &&MJ.waitsCache.tenpai!=null&&mjPredFresh(MJ.waitsCache);
        if(!you.tenpai&&MJ.sel!=null&&you.isTurn){
          if(!cFresh&&!MJ.waitsPend) mjFetchWaits(MJ.sel);   // 缓存缺/过期 → 自动补取
          if(cFresh){
          var pvTxt='打 '+mjTileName(MJ.sel)+' → ';
          if(MJ.waitsCache.tenpai){
            pvTxt+='听 '+MJ.waitsCache.waits.map(function(t){ return mjTile(t,'sm'); }).join('');
          } else {
            var shN=MJ.waitsCache.shanten;
            pvTxt+=(shN===1?'一向听':(shN===2?'两向听':(shN===3?'三向听':shN+' 向听')));
            /* 一向听只在小进张时显示（2026-11-12 用户拍板：进张一多就是一坨，
               只有坎张/边张/双碰这类「就差一张」的形状才值得画）：
               accepts ≤3 种才展示，否则只报「一向听」；打出去直接听牌的
               「听 [小图]」不受影响。 */
            if(shN===1&&MJ.waitsCache.accepts
                &&MJ.waitsCache.accepts.length
                &&MJ.waitsCache.accepts.length<=3){
              pvTxt+=' · 进 '+MJ.waitsCache.accepts.map(function(t){
                return mjTile(t,'sm'); }).join('')+' 后听牌';
            }
          }
          bar+='<div class="hint" style="display:block;margin:6px 0">'+pvTxt+'</div>';
          }
        }
      if(you.tenpai){
        /* 待牌直接画小牌图（2026-11-12 用户拍板：纯文字不好认，waits 已改发牌 id） */
        var wts=(you.waits||[]);
        var wHtml=wts.length?wts.map(function(t){ return mjTile(t,'sm'); }).join('')
          :'（待的牌无役或已断张）';
        bar+='<div class="hint" style="display:block;margin:6px 0">已听牌 · 待 '+wHtml+'</div>';
      } else if(you.isTurn){
        bar+='<div class="hint" style="display:block;margin:6px 0">尚未听牌</div>';
      }
      bar+='<button class="btn primary" data-mjact="discard"'+(MJ.sel==null?' disabled':'')+'>打 '+(selName||'…')+'</button>';
      if(o.riichi) bar+='<button class="btn" data-mjact="riichi"'+(MJ.sel==null?' disabled':'')+'>立直</button>';
      if(o.tsumo) bar+='<button class="btn primary" data-mjact="tsumo">自摸！</button>';
      (o.ankan||[]).forEach(function(t){ bar+='<button class="btn" data-mjkan="'+t+'">暗杠 '+mjTileName(t)+'</button>'; });
      (o.kakan||[]).forEach(function(t){ bar+='<button class="btn" data-mjkakan="'+t+'">加杠 '+mjTileName(t)+'</button>'; });
      if(o.nine) bar+='<button class="btn ghost small" data-mjact="nine">九种九牌</button>';
      if(!selName&&!o.tsumo&&!(o.ankan||[]).length&&!(o.kakan||[]).length) bar+='<span class="hint">点一张牌再打（'+(secs!=null?secs+'s':'')+' 内超时自动摸切）</span>';
    } else {
      bar+='<span class="hint">等 '+esc(st.turnName)+' 行动。掉线超时有自动摸切，不用干等。</span>';
    }
    html+='<div class="tbl-actions"><div class="act-btns">'+bar+'</div>'
      +'<div class="act-side"><span class="act-timer">'+(secs!=null?secs+'s':'—')+'</span>'
      +'<span class="act-note">'+(st.phase==='call'?'鸣牌窗口':(you.isTurn?'轮到你出牌':'等待对手'))
        +' · 余 '+(st.wallLeft||0)+' 张</span></div>'
      /* 倒计时条 = 游戏内元素，贴台面底边（牌/操作行下面）；
         旧版挂窗口底边被用户毙了（2026-11-12：放到牌下面，别放窗口外） */
      +'<div class="mj-timeline"></div></div></div>';
  } else {
    html+='<div class="tbl-hint">观战位：看得到牌河，看不到任何人的手牌。</div>';
  }
  html+='</div>'+tableLogHtml(st.log,'本局战报');
  html+='<div class="g-actions" style="justify-content:flex-start;align-items:center;gap:12px">'
    +'<button class="btn ghost small" data-mjact="exit">暂离牌桌</button>'
    +'<button class="btn ghost small" data-mjact="fs">全屏</button>'
    +'<span class="hint" style="font-size:12px">座位和手牌留着，回来接着打</span></div>';
  // 结算停留确认页（2026-11-12 用户拍板）：和牌/流局后先摆出「谁和几番、各家 ± 多少」，
  // 任意玩家点「继续」就开下一局；没人点服务端 RESULT_SECS 超时自动开。
  if(st.phase==='result'&&st.result){
    var rs=st.result;
    var rrows=(rs.rows||[]).map(function(r){
      var d=r.delta||0;
      var mid=r.win&&r.han!=null?(r.han+'番'+r.fu+'符')
        :(r.tenpai!=null?(r.tenpai?'听牌':'未听'):'');
      return '<div class="mj-row'+(r.win?' win':'')+'">'
        +'<span class="mj-rname">'+esc(r.name)+'</span>'
        +(mid?'<span class="mj-rmid">'+mid+'</span>':'')
        +'<span class="mj-rpts mono">'+(r.pts!=null?r.pts+' 点':'')+'</span>'
        +'<span class="mj-rdelta mono '+(d>0?'up':(d<0?'dn':'z'))+'">'+(d>0?'+'+d:String(d||'±0'))+'</span>'
        +'</div>';
    }).join('');
    html+='<div class="mj-result"><div class="mj-result-card">'
      +'<div class="mj-result-head"><b>'+esc(rs.head||'本局结束')+'</b>'
      +'<span class="mj-result-sub">'+esc(rs.sub||'')+'</span></div>'
      +((rs.tiles&&rs.tiles.length)?(function(){
        /* 胡牌牌面：左边排序好的副牌 + 隔开一截的最右胡牌张（2026-11-12 用户拍板，
           雀魂口径）。最后一列独立不排序；流局 tiles 无「胡牌张」概念但同样 13+0，
           荣和/自摸时 tiles = 手牌 + [胡的那张] */
        var ts=rs.tiles.slice();
        var win=ts.pop();
        ts.sort(function(a,b){ return a-b; });
        /* 副露（碰/吃/杠）单独成组摆在手牌左边：2026-11-15 报障——原来结算页只画手牌，
           鸣过牌的玩家副露整块消失，看不出这手是怎么和的 */
        var melds=(rs.melds||[]).map(function(g){
          return '<span class="mj-result-meld">'
            +g.slice().sort(function(a,b){ return a-b; })
              .map(function(t){ return mjTile(t,'sm'); }).join('')
            +'</span>';
        }).join('');
        return '<div class="mj-result-tiles">'+melds
          +ts.map(function(t){ return mjTile(t,'sm'); }).join('')
          +mjTile(win,'sm win-last')+'</div>';
      })():'')
      +'<div class="mj-result-rows">'+rrows+'</div>'
      /* 役种明细（2026-11-12 用户拍板：像雀魂那样列断幺九/宝牌/立直…每役番数） */
      +(function(){
        var bl=(rs.rows||[]).filter(function(r){ return r.win&&r.yakus&&r.yakus.length; })
          .map(function(r){
            return '<div class="mj-yaku"><b>'+esc(r.name)+'</b>'
              +r.yakus.map(function(y){ return '<span class="y">'+esc(y.n)+' <i>'+y.h+'番</i></span>'; }).join('')
              +'</div>';
          }).join('');
        return bl?'<div class="mj-result-yakus">'+bl+'</div>':'';
      })()
      +'<button class="btn primary" data-mjact="next">'+(rs.final?'看最终排名 →':'继续下一局 →')+'</button>'
      +'<div class="hint" style="margin-top:6px">任意玩家点了就开 · 没人点 <b class="mjsecs" data-dl="'
      +(st.resultEndsAt||0)+'">'+(st.resultEndsAt?(mjTimerSec(st.resultEndsAt)||0):'20')
      +'s</b> 后自动开</div>'
      +'</div></div>';
  }
  host.innerHTML=html;
  mjBind(); mjFit(); mjTimeLine();
  /* 皮肤开关（.mj-live）：只有真的坐在牌桌（.tbl 渲染出来了）才挂上。
     手机横屏皮肤与桌面皮肤（min-width:1024 第二入口）都靠它区分大厅/对局——
     没有它桌面大厅会被剥掉面板壳、房号条的「复制邀请」也会被藏掉。 */
  document.body.classList.toggle('mj-live', !!host.querySelector('.tbl'));
  // I-13：回写重建前的手牌横滚位置
  if(prevScroll>0){ var mh=host.querySelector('.mhand'); if(mh) mh.scrollLeft=prevScroll; }
}
// 全屏状态变化：换「全屏 / 退出全屏」文案（桌面按 Esc 退出也要跟得上）
document.addEventListener('fullscreenchange',function(){
  var b=document.querySelector('[data-mjact="fs"]');
  if(b) b.textContent=document.fullscreenElement?'退出全屏':'全屏';
});
document.addEventListener('webkitfullscreenchange',function(){
  var b=document.querySelector('[data-mjact="fs"]');
  if(b) b.textContent=document.webkitFullscreenElement?'退出全屏':'全屏';
});
// 点空白处取消选牌（2026-11-12 用户拍板）：没落在手牌区/操作按钮上的点击都算取消。
// 模块顶层只注册一次；MJ.sel 只有对局里会置值，其他视图点了也无事发生。
document.addEventListener('click',function(e){
  if(MJ.sel==null) return;
  if(e.target.closest('.mhand,[data-mjact],[data-mjcall],[data-mjkan],[data-mjkakan],.bet-stepper')) return;
  MJ.sel=null;
  Array.prototype.forEach.call(document.querySelectorAll('.mhand .mtile'),function(x){
    x.classList.remove('sel','kin');
  });
  Array.prototype.forEach.call(document.querySelectorAll('.opp-river .mtile'),function(x){
    x.classList.remove('same');
  });
  var btn=document.querySelector('[data-mjact="discard"]');
  if(btn){ btn.disabled=true; btn.textContent='打 …'; }
});
/* 点选预判（2026-11-12 用户拍板）：非听牌时选中一张 → 服务端算「打出这张后
   听什么 / 还差几向」。结果存 MJ.waitsCache（tile 键），重建时仍选中同一张就
   直接复用；听牌态已有 you.waits 不发请求。 */
function mjFetchWaits(t){
  if(MJ.waitsPend) return;
  MJ.waitsPend=true;
  roomPost('/api/mj/waits',{room:MJ.room,token:MJ.token,tile:t},function(err,d){
    MJ.waitsPend=false;
    if(err||!d) return;
    MJ.waitsCache=d;
    if(MJ.sel===d.tile) mjRender();  // 仍选中这张 → 带着预判重建一次
  });
}
/* 缓存保鲜核对（2026-11-12 用户报「提前选牌后轮到自己算错听牌」根因：
   别人回合 room.drawn 是对方的摸牌，老路由拿它算出了垃圾预判还进了缓存。
   后端现在只在自己回合受理并回传 rest=打出该牌后的手牌；前端拿当前
   手牌+摸牌重算比对，不匹配（上一轮的残留缓存等）就当缓存失效重取。 */
function mjPredFresh(c){
  var st=MJ.view||{},you=st.you||{},t=c.tile;
  var rest=(you.hand||[]).filter(function(x){ return x!==t; });
  if(you.drawn!=null&&t!==you.drawn) rest=rest.concat([you.drawn]);
  rest.sort(function(a,b){ return a-b; });
  var cr=(c.rest||[]).slice().sort(function(a,b){ return a-b; });
  return cr.length===rest.length&&cr.every(function(v,i){ return v===rest[i]; });
}
// 每次整块重建后都要重跑：onclick= 直接赋值可重复执行；document 级委托在模块顶层只注册一次。
function mjBind(){
  // I-13：手势护栏——触摸滚动期间推迟整块重绘（touchend/cancel 后下一拍自然跟上）
  var mh0=document.querySelector('.mhand');
  if(mh0){
    mh0.addEventListener('touchstart',function(){ MJ_TOUCH=true; },{passive:true});
    mh0.addEventListener('touchend',function(){ MJ_TOUCH=false; },{passive:true});
    mh0.addEventListener('touchcancel',function(){ MJ_TOUCH=false; },{passive:true});
  }
  /* 底注步进器（拍板口）：值存 MJ.bet 模块变量，轮询重建不冲；±5 步进，下限 0 */
  Array.prototype.forEach.call(document.querySelectorAll('.bet-stepper [data-bet]'),function(b){
    b.onclick=function(){
      var d=parseInt(b.getAttribute('data-bet'),10)||0;
      MJ.bet=Math.max(0,(MJ.bet||0)+d);
      var box=b.closest('.bet-stepper'), vEl=box?box.querySelector('.bet-val'):null;
      if(vEl) vEl.textContent=MJ.bet;
    };
  });
  /* AI 补位步进器（2026-11-12 拍板）：值存 MJ.ai，±1 步进，0-3；有 AI 的局服务端拒底注 */
  Array.prototype.forEach.call(document.querySelectorAll('.bet-stepper [data-ai]'),function(b){
    b.onclick=function(){
      var d=parseInt(b.getAttribute('data-ai'),10)||0;
      MJ.ai=Math.min(3,Math.max(0,(MJ.ai||0)+d));
      var box=b.closest('.bet-stepper'), vEl=box?box.querySelector('.bet-val'):null;
      if(vEl) vEl.textContent=MJ.ai;
    };
  });
  /* F-05：700ms 轮询整块重建大厅会清掉勾选；勾选状态存 MJ.east，重建时按它回填 */
  var eastEl=document.getElementById('mjEast');
  if(eastEl) eastEl.onchange=function(){ MJ.east=eastEl.checked; };
  Array.prototype.forEach.call(document.querySelectorAll('[data-mjact]'),function(b){
    var act=b.getAttribute('data-mjact');
    b.onclick=function(){
      if(act==='start'){ var betVal=MJ.bet||0;
        var eastEl=document.getElementById('mjEast');
        /* 单人直接开（2026-11-12 用户拍板）：结算卡上点「再来一局」，缺几个座就
           自动补几个 AI，不用手动调「AI 补位」步进器；有 AI 的局不设底注，
           bet 自动归零（服务端对 bet>0+补位仍会拦，这里直接不发） */
        var aliveN=0;
        ((MJ.view||{}).seats||[]).forEach(function(s){ if(!s.ai&&!s.left) aliveN++; });
        var shortN=Math.max(0,4-aliveN);
        if(shortN>0) betVal=0;
        roomPost('/api/mj/start',{room:MJ.room,token:MJ.token,bet:betVal>0?betVal:undefined,
          eastOnly:!!(eastEl&&eastEl.checked),ai:Math.max(MJ.ai||0,shortN)},function(err,d){ if(err) roomStatus('mjStatus',err,true); else if(d.state) mjApply(d.state); }); }
      else if(act==='discard'){ if(MJ.sel!=null) mjAct({kind:'discard',tile:MJ.sel}); }
      else if(act==='riichi'){ if(MJ.sel!=null) mjAct({kind:'riichi',tile:MJ.sel}); }
      else if(act==='tsumo'){ mjAct({kind:'tsumo'}); }
      else if(act==='nine'){ mjAct({kind:'nine'}); }
      else if(act==='next'){ mjAct({kind:'continue'}); }  /* 结算停留确认页：继续下一局 */
      else if(act==='fs'){
        /* 全屏（2026-11-12 用户拍板：手机横屏把浏览器工具条吃掉的高度抢回来）；
           进全屏后顺手请求锁横屏（Android Chrome 支持，iOS/桌面静默忽略）。 */
        var de=document.documentElement;
        if(document.fullscreenElement||document.webkitFullscreenElement){
          (document.exitFullscreen||document.webkitExitFullscreen||function(){}).call(document);
        } else {
          var rq=de.requestFullscreen||de.webkitRequestFullscreen;
          if(rq){
            var p=rq.call(de);
            if(p&&p.then) p.then(function(){
              try{ if(screen.orientation&&screen.orientation.lock)
                screen.orientation.lock('landscape').catch(function(){}); }catch(e){}
            }).catch(function(){});
          }
        }
      }
      else if(act==='exit'){
        var lv=MJ.view||{}, live=(lv.status==='playing'&&lv.phase!=='over');
        if(live){
          /* 同 ddz：局中只暂离，不清 token、不放弃座位（I-07） */
          roomPost('/api/room/leave',{game:'mj',room:MJ.room,token:MJ.token,mode:'passive'},function(){});
          awaySave('mj',MJ.room,MJ.token,(lv.you&&lv.you.name)||'');
          MJ.room=null; MJ.sel=null; MJ.view=null; mjSave(); renderMj();
          roomStatus('mjStatus','已暂离，座位和手牌留着；上面点「回到牌桌」就能接着打');
        } else {
          roomPost('/api/room/leave',{game:'mj',room:MJ.room,token:MJ.token},function(){});
          awayAbandon('mj',MJ.room);
          MJ.room=null;MJ.token=null;MJ.sel=null;MJ.view=null;mjSave();renderMj();
        }
      }
    };
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-mjcall]'),function(b){
    var kind=b.getAttribute('data-mjcall');
    b.onclick=function(){
      if(kind==='pass'){ mjAct({kind:'pass'}); return; }
      var body={kind:kind};
      if(kind==='chi'){
        // 自动凑顺子：从自己手牌里找与鸣牌相邻的同花色两张
        var st=MJ.view, tile=st.claimTile, ty=tile>>2, base=ty-(ty%9);
        var hand=(st.you&&st.you.hand)||[];
        var found=null;
        [ty-2,ty-1,ty].some(function(a){
          if(a<base||a+2>base+8) return false;
          var need=[a,a+1,a+2]; need.splice(need.indexOf(ty),1);
          var pool=hand.filter(function(t){ return (t>>2)>=base&&(t>>2)<=base+8&&t!==tile; });
          var pick=[];
          for(var i=0;i<need.length;i++){
            var hit=null;
            for(var j=0;j<pool.length;j++){
              if((pool[j]>>2)===need[i]&&pick.indexOf(pool[j])<0){ hit=pool[j]; break; }
            }
            if(hit==null){ return false; }
            pick.push(hit);
          }
          found=pick; return true;
        });
        if(!found){ roomStatus('mjStatus','手牌凑不出吃的顺子',true); return; }
        body.tiles=found;
      }
      mjAct(body);
    };
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-mjkan]'),function(b){
    b.onclick=function(){ mjAct({kind:'ankan',tile:parseInt(b.getAttribute('data-mjkan'),10)}); };
  });
  // 全屏按钮：不支持 Fullscreen API 的环境（iOS iPhone）直接藏掉
  var fsBtn=document.querySelector('[data-mjact="fs"]');
  if(fsBtn&&!(document.documentElement.requestFullscreen||document.webkitRequestFullscreen)) fsBtn.style.display='none';
  Array.prototype.forEach.call(document.querySelectorAll('[data-mjkakan]'),function(b){
    b.onclick=function(){ mjAct({kind:'kakan',tile:parseInt(b.getAttribute('data-mjkakan'),10)}); };
  });
  // 点牌选中（手牌 + 摸牌）
  // 再点同一张 = 直接打出（2026-11-12 用户反馈：点浮起的牌不该缩回去，雀魂同口径）；
  // 没轮到你（或不在出牌阶段）才退回取消选中。同型高亮（kin）只是视觉提示。
  Array.prototype.forEach.call(document.querySelectorAll('.mhand .mtile[data-mtile]'),function(el){
    el.onclick=function(){
      var t=parseInt(el.getAttribute('data-mtile'),10);
      if(MJ.sel===t){
        var st=MJ.view||{}, you=st.you||{};
        if(st.phase==='discard'&&you.isTurn){ mjAct({kind:'discard',tile:t}); return; }
        MJ.sel=null;   // 非自己出牌阶段：退回取消选中（老口径）
      } else MJ.sel=t;
      // 未听牌时点选 → 异步取「打出这张后听什么/还差几向」预判（听牌态走 you.waits）
      if(MJ.sel===t&&(MJ.view||{}).phase==='discard'
          &&!((MJ.view||{}).you||{}).tenpai) mjFetchWaits(t);
      var kinBase=MJ.sel!=null?(MJ.sel>>2):null;
      Array.prototype.forEach.call(document.querySelectorAll('.mhand .mtile'),function(x){
        var v=parseInt(x.getAttribute('data-mtile'),10);
        x.classList.toggle('sel',v===MJ.sel);
        x.classList.toggle('kin',kinBase!=null&&(v>>2)===kinBase);  // I-15a：同型高亮跟随点选
      });
      var btn=document.querySelector('[data-mjact="discard"]');
      if(btn){ btn.disabled=(MJ.sel==null); btn.textContent='打 '+(MJ.sel!=null?mjTileName(MJ.sel):'…'); }
      /* 河牌同种高亮即时跟随点选（与手牌 kin 同口径：t>>2 同种，含赤牌）；
         下一次 700ms 重建会由 mjRiverHtml 按 MJ.sel 预置，两种路径口径一致 */
      Array.prototype.forEach.call(document.querySelectorAll('.opp-river .mtile[data-mtile]'),function(x){
        var v=parseInt(x.getAttribute('data-mtile'),10);
        x.classList.toggle('same',kinBase!=null&&(v>>2)===kinBase);
      });
    };
  });
}
function mjCreate(){
  var name=$('mjName').value.trim();
  if(!name){ roomStatus('mjStatus','先起个名',true); return; }
  roomPost('/api/mj/create',{name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('mjStatus',err,true); return; }
    MJ.room=d.room; MJ.token=d.token; MJ.sel=null; mjSave();
    awayAbandon('mj'); renderMj();
  });
}
function mjJoin(){
  var name=$('mjName').value.trim(), code=$('mjCode').value.trim();
  if(!name){ roomStatus('mjStatus','先起个名',true); return; }
  if(!/^\d{4}$/.test(code)){ roomStatus('mjStatus','房间号是 4 位数字',true); return; }
  roomPost('/api/mj/join',{room:code,name:name,token:MJ.token||'',pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('mjStatus',err,true); return; }
    MJ.room=d.room; MJ.token=d.token||null; MJ.sel=null; mjSave(); renderMj();
    if(d.spectator) roomStatus('mjStatus','局已经开了或人满了，你现在是观战位；之前暂离过可点「回到牌桌」');
    else awayAbandon('mj',d.room);
  });
}
// 进房 / 回大厅唯一入口（boot.js showView 与邀请自动进房都调它）：重载会话 → 预热牌图 →
// 停旧轮询 → 清本地选中，再按有无 room 分流；牌桌分支先同步拉一次 state，再起 700ms 轮询 + 1s 心跳。
function renderMj(){
  var p=$('mjPanel');
  mjLoad(); mjPreloadTiles(); mjStopPoll(); MJ.key=''; MJ.sel=null;
  var q=roomUrlCode('mj');
  if(!MJ.room){
    p.innerHTML=roomLobbyHtml({title:'璃魂麻将',pfx:'mj',
      sub:'4 人半庄（东1–南4），25000 点起：立直、赤宝、里宝、供托、本场全都有。役种和点数由经过对局验证的开源引擎算，牌山只在服务端。掉线的座位自动摸切、鸣牌自动过，回来即接管。终局顺位 +10/+6/+3/+1，每天前 6 场记分。',
      urlCode:q, backHtml:awayBanner('mj'),
      lb:{rows:'mjRows',title:'璃魂头名榜',sub:'生涯半庄头名'}});
    $('mjCreate').onclick=mjCreate; $('mjJoin').onclick=mjJoin;
    // 役种速查用 insertAdjacentHTML——innerHTML+= 会重新解析整个容器，
    // 把上面刚绑好的 onclick 全部冲掉（A-03 同坑）
    p.insertAdjacentHTML('beforeend','<div class="panel" style="margin-top:16px"><details><summary class="section-title" style="cursor:pointer">役种速查（新手先看这个）</summary>'
      +'<div class="d-list">'+MJ_YAKU_HELP+'</div></details></div>');
    if($('mjBack')) $('mjBack').onclick=function(){
      awayBack('mj','mjStatus',function(r,t){ MJ.room=r;MJ.token=t;mjSave(); },renderMj);
    };
    if($('mjGiveUp')) $('mjGiveUp').onclick=function(){
      awayAbandon('mj'); MJ.token=null;mjSave();renderMj();
    };
    if(q) $('mjCode').value=q;
    if(presetName()) $('mjName').value=presetName();
    loadLeaderboard('mj','mjRows',function(x){
      return '<div class="d-item"><b>'+esc(x.name)+'</b>头名 '+x.firsts+' 次 · '+esc(x.tier)+'</div>';
    });
    return;
  }
  // 报错条放牌桌前面（同 ddzStatus：拼在后面时手机上看不见）
  p.innerHTML='<div class="composer-status" id="mjStatus"></div><div id="mjGame"></div>';
  mjFetch();
  mjStartPoll();
  mjStartTick();
}

// 纯静态文案（役种速查），与 gq/games/mj.py 的役种表保持同步；放模块尾部避免打断主流程阅读。
var MJ_YAKU_HELP =
  '<div class="d-item"><b>1 番</b>立直 · 门前自摸 · 平和 · 断幺九 · 役牌（三元牌/自风/场风）· 一发 · 里宝计番</div>'
  +'<div class="d-item"><b>2 番</b>三色同顺 · 一气通贯 · 混全带幺九 · 七对子 · 对对和 · 三杠子 · 双立直 · 三色同刻</div>'
  +'<div class="d-item"><b>3-6 番</b>混一色 · 纯全带幺九 · 二杯口 · 小三元</div>'
  +'<div class="d-item"><b>役满</b>国士无双 · 大三元 · 四暗刻 · 清一色九莲宝灯（鸣牌后就别想了——门前限定的一律作废）</div>'
  +'<div class="d-item"><b>新手三句话</b>① 别拆对子，先凑顺子 ② 字牌单张早点打 ③ 看见「听牌 · 待」就等着荣和或自摸，别乱鸣牌破听</div>';

export { MJ, mjStopPoll, mjFetch, renderMj, mjSave };  // mjSave 同 ddzSave：roomAutoJoin 要用（I-32）  // mjSave 同 ddzSave：roomAutoJoin 要用（I-32）
