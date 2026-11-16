/* gomoku.js — 线上五子棋前端（前端拆分步 5 第三个游戏，A 路 I-29/I-31④ 开工前拆出）
 * 从 boot.js 逐字迁出（2026-11-06）：会话/轮询/画布/弹幕/开房进房/接盘退位。
 * 唯一非逐字处：结算后刷新通行证的 passBoot() 改走 BOOT_REFRESH hook——
 * boot.js 已 import 本文件，反向 import 会成环，由 boot.js gSetBootRefresh(passBoot) 注入。
 * 依赖：core.js（$/esc/toastPts）、store.js（S）、room.js（avImg/loadLeaderboard）、http.js（apiPost/getKinv） */
/* 本文件最容易踩的坑：
   ① 画布是整块重绘、不是增量：任何视觉变化都得进 gApply 的 boardKey，否则画面不动。
   ② 座位 / 观战身份以服务端 state.you 为准，localStorage 里的 G.color 只是缓存。
   ③ 按钮不在 render 里绑 onclick：boot.js 用 [data-g] 全局委托调 gAction，重绘后无需重绑。 */
import { $, esc, fmt, toastGrant, HARDSHIP_TIP, notify } from './core.js';
import { confirmAction } from './ui.js';
import { S } from './store.js';
import { avImg, loadLeaderboard, seatPubAttr, seatNameHtml } from './room.js';
import { apiPost, getKinv } from './http.js';

var BOOT_REFRESH=null;  // 结算后刷新顶栏积分/图鉴用，boot.js 注入 passBoot
function gSetBootRefresh(fn){ BOOT_REFRESH=fn||null; }
// 人机模式入口：boot.js 注入 renderGomokuAI（js/gomokuai.js）——hook 反注入避免两个文件循环 import
var GAI_ENTRY=null;
function gSetAIEntry(fn){ GAI_ENTRY=fn||null; }

/* ---------- gomoku ---------- */
// color 是「我执哪色」的本地缓存（权威在服务端 state.you）；key / chromeKey / chatKey 是
// 三块 DOM 各自的内容指纹，gApply 靠它们做差量重绘，避免 1.5s 一拍整屏闪。
var G={room:null,token:null,color:null,name:null,view:null,urlCode:'',pollTimer:null,key:'',chromeKey:'',prevStatus:''};
var GSIZE=15;

// 会话存 localStorage 'gq-gomoku'（房号 / token / 颜色 / 名字）；颜色只是缓存，
// 服务端每拍 state.you 才是权威（再来一局会换先，颜色会变）。
function gLoadSession(){
  var s=null;
  try{ s=JSON.parse(localStorage.getItem('gq-gomoku')||'null'); }catch(e){}
  G.room=(s&&s.room)?String(s.room):null;
  G.token=(s&&s.token)?String(s.token):null;
  G.color=(s&&(s.color==='black'||s.color==='white'))?s.color:null;
  G.name=(s&&s.name)?String(s.name):null;
}
function gSaveSession(){
  try{ localStorage.setItem('gq-gomoku',JSON.stringify({room:G.room,token:G.token,color:G.color,name:G.name})); }catch(e){}
}
function gClearSession(){
  G.room=null; G.token=null; G.color=null; G.name=null;
  try{ localStorage.removeItem('gq-gomoku'); }catch(e){}
}
// 统一请求壳：非 2xx 取服务端 error 文案当 err，网络 / 解析失败统一成「连不上了」，
// 调用方只需要「有 err 就弹状态条」。
function gPost(url,body,cb){
  apiPost(url,body)
    .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
    .then(function(res){ cb(res.ok?null:(res.d.error||'出了点问题'), res.d); })
    .catch(function(){ cb('连不上了，稍后再试'); });
}
function gStatus(msg,isErr){
  var el=$('gStatus'); if(!el) return;
  el.textContent=msg||'';
  el.className='composer-status'+(isErr?' err':(msg?' ok':''));
}
// [data-g] 的全局委托入口（boot.js 注册）：act 是按钮上的 data-g 值，
// el 用来取 data-seat 之类的额外参数；这里只做分发，具体动作都在下面的 gXxx。
function gAction(act,el){
  if(act==='copy') gCopyInvite();
  else if(act==='rematch') gRematch();
  else if(act==='exit') gExit();
  else if(act==='step') gStep();
  else if(act==='take') gTake(el);
  else if(act==='swapdo') gSwap('swap');    // I-29：白方吃掉黑方第 1 手改执黑
  else if(act==='swapkeep') gSwap('keep');  // I-29：白方明确不换（直接落子也是默示不换）
  else if(act==='resign') gResign();        // I-31④：投降 = rated 判负，与退座严格两回事
}
function gCopyInvite(){
  var st=G.view; if(!st) return;
  var link=location.protocol==='file:'?'':location.origin+location.pathname+'?gomoku='+st.code+(getKinv()?'&k='+encodeURIComponent(getKinv()):'');
  var text='来下五子棋，房间号 '+st.code+(link?' · 点这个直接进：'+link:'');
  function done(){ gStatus('已复制，去粘贴'); }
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

// 本视图唯一入口（boot.js showView / 邀请自动进房都调它）：没有 room 画大厅，
// 有 room 就重建牌桌骨架——注意画布节点是新建的，必须重新 gSetupCanvas 并清空三个指纹。
function renderGomoku(){
  var p=$('gPanel');
  gLoadSession();
  gStopPoll();
  if(!G.room){
    p.innerHTML='<div class="section-title">线上五子棋</div>'
      +'<p class="section-sub">建个房，把房间号甩进群里；对方输号进来就能下。15 路棋盘，五连胜，再来一局自动换先。人在房间满员时进来就是观战位。</p>'
      +'<div class="g-lobby">'
      +'<input id="gName" maxlength="16" placeholder="先起个名（16 字内）">'
      +'<div class="g-form-row"><button class="btn primary" id="gCreate">开新房 →</button></div>'
      +'<div class="g-form-row"><input id="gCode" class="g-code-in" maxlength="4" inputmode="numeric" placeholder="房间号">'
      +'<button class="btn" id="gJoin">进房 →</button></div>'
      +'<div class="g-form-row"><button class="btn" id="gAI">单挑 AI（5 档难度，3 起可押注）→</button></div>'
      +'<div class="composer-status" id="gStatus"></div>'
      +(G.urlCode?'<div class="hint">链接里带了房间号 <b class="mono">'+esc(G.urlCode)+'</b>，填个名就能进。</div>':'')
      +'</div>'
      +'<div class="lb" style="margin-top:20px"><div class="lb-head"><b>五子棋段位榜</b><span>生涯胜场 · 胜率（满 10 胜负局起算）</span></div><div id="gkRows"><div class="empty">加载中…</div></div></div>';
    $('gCreate').onclick=gCreate;
    $('gJoin').onclick=gJoin;
    if($('gAI')) $('gAI').onclick=function(){ if(GAI_ENTRY) GAI_ENTRY(); };
    if(G.urlCode) $('gCode').value=G.urlCode;
    if(S.PASS&&S.PASS.authed&&S.PASS.name&&!$('gName').value) $('gName').value=S.PASS.name;
    loadLeaderboard('gomoku','gkRows',function(x){
      // I-31①：胜率 = 胜/(胜+负)，服务端门槛 ≥10 局才给 rate，不足显示「—」
      var rate=(x.rate!=null)?(' · 胜率 '+x.rate+'%'):' · 胜率 —';
      return '<div class="d-item"><b>'+esc(x.name)+'</b>'+x.wins+' 胜'+rate+' · '+esc(x.tier)+'</div>';
    });
    return;
  }
  p.innerHTML='<div class="g-topbar" id="gTop"></div>'
    +'<div class="g-board-wrap" id="gBoardWrap"><canvas id="gBoard"></canvas></div>'
    +'<div class="g-chat"><div class="g-sticker-pick" id="gStickerPick" hidden></div>'
    +'<div class="g-chat-log" id="gChatLog"></div>'
    +'<div class="g-chat-row"><button class="btn small" id="gStickerBtn" type="button">表情</button>'
    +'<input id="gChatText" maxlength="50" placeholder="弹幕：说点场面话（50 字内）">'
    +'<button class="btn small" id="gChatSend">发</button></div></div>'
    +'<div class="g-actions" id="gActions"></div>'
    +'<div class="composer-status" id="gStatus"></div>';
  $('gBoard').addEventListener('click',gTap);
  $('gChatSend').onclick=function(){ gChatSend(); };
  $('gChatText').addEventListener('keydown',function(e){ if(e.key==='Enter'){ e.preventDefault(); gChatSend(); } });
  $('gStickerBtn').onclick=gToggleStickers;
  G.key=''; G.chromeKey=''; G.chatKey=''; G.prevStatus='';
  gSetupCanvas();
  gFetchState();
  gStartPoll();
}
var G_JOIN_BUSY=false;   // 建房/进房 in-flight 防抖：双击会造两间房或把自己降成观战
function gCreate(){
  var name=$('gName').value.trim();
  if(!name){ gStatus('先起个名',true); return; }
  if(G_JOIN_BUSY) return;
  G_JOIN_BUSY=true;
  gPost('/api/gomoku/create',{name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    G_JOIN_BUSY=false;
    if(err){ gStatus(err,true); return; }
    G.room=d.room; G.token=d.token; G.color=d.color;
    gSaveSession(); renderGomoku();
  });
}
function gJoin(){
  var name=$('gName').value.trim(), code=$('gCode').value.trim();
  if(!name){ gStatus('先起个名',true); return; }
  if(!/^\d{4}$/.test(code)){ gStatus('房间号是 4 位数字',true); return; }
  if(G_JOIN_BUSY) return;
  G_JOIN_BUSY=true;
  gPost('/api/gomoku/join',{room:code,name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    G_JOIN_BUSY=false;
    if(err){ gStatus(err,true); return; }
    G.name=name;
    G.room=d.room; G.token=d.spectator?d.spec:d.token; G.color=d.spectator?null:d.color;
    gSaveSession(); renderGomoku();
    if(d.spectator) gStatus('座位满了，你现在是观战位，可以发言和接盘');
  });
}
// 关页 / 切走时补一发离场：普通 fetch 在 pagehide 阶段会被浏览器掐掉，sendBeacon 不保证
// 服务端一定收到，所以只是个尽力而为的提示，真正确认靠服务端 presence 超时。
function gBeaconLeave(mode){
  if(G.room&&G.token&&navigator.sendBeacon){
    navigator.sendBeacon('/api/gomoku/leave',
      new Blob([JSON.stringify({room:G.room,token:G.token,mode:mode||'passive'})],{type:'application/json'}));
  }
}
function gExit(){ gBeaconLeave('active'); gClearSession(); renderGomoku(); }
// 下面五个动作（再来一局 / 接盘 / 退座 / 换边 / 投降）是同一套模式：
// 成功后先更新本地身份缓存，清空增量指纹强制整屏重画，再把响应里的 state 直接 apply——不等下一拍轮询。
function gRematch(){
  gPost('/api/gomoku/rematch',{room:G.room,token:G.token},function(err,d){
    if(err){ gStatus(err,true); return; }
    if(d.color){ G.color=d.color; gSaveSession(); }
    G.key=''; G.chromeKey='';
    gApply(d.state);
    gStatus('换先重来，这局执黑的先走');
  });
}
function gTake(btn){
  var seat=btn?btn.getAttribute('data-seat'):'';
  gPost('/api/gomoku/takeover',{room:G.room,token:G.token,seat:seat},function(err,d){
    if(err){ gStatus(err,true); return; }
    G.token=d.token; G.color=d.color; gSaveSession();
    G.key=''; G.chromeKey='';
    gApply(d.state);
    gStatus('接盘成功，这局接着下');
  });
}
function gStep(){
  gPost('/api/gomoku/stepdown',{room:G.room,token:G.token},function(err,d){
    if(err){ gStatus(err,true); return; }
    G.color=null; gSaveSession();
    G.key=''; G.chromeKey='';
    gApply(d.state);
    gStatus('退到观战了，想玩随时接回去');
  });
}
function gSwap(act){
  gPost('/api/gomoku/swap',{room:G.room,token:G.token,act:act},function(err,d){
    if(err){ gStatus(err,true); return; }
    if(d.color){ G.color=d.color; gSaveSession(); }
    G.key=''; G.chromeKey='';
    gApply(d.state);
    gStatus(act==='swap' ? '已换边：你执黑，黑方那颗子归你，该你落子' : '不换了，继续执白');
  });
}
function gResign(){
  /* 2026-11-15：投降是不可逆后果，改走站内 Dialog：写清「按失败结算、对手获胜」，
     红键「投降并判负」，默认焦点在取消；提交中防重复。 */
  confirmAction({
    title:'投降这一局？', danger:true,
    body:'这局立刻按失败结算，对手获胜，段位与战绩都会记这一负。',
    okText:'投降并判负', failText:'没投成，稍后再试',
    onConfirm:function(){
      return new Promise(function(resolve,reject){
        gPost('/api/gomoku/resign',{room:G.room,token:G.token},function(err,d){
          if(err){ reject(new Error(err)); return; }
          G.key=''; G.chromeKey='';
          gApply(d.state);
          if(d.ptsGain) toastGrant(d.ptsGain,'五子棋',d.hardship);
          gStatus(d.hardship?HARDSHIP_TIP:('已投降，这局记一负'+(d.ptsGain?(' · 安慰 +'+fmt(d.ptsGain)+' 分'):'')));
          resolve(true);
        });
      });
    }
  });
}
function gToggleStickers(){
  var pick=$('gStickerPick'), btn=$('gStickerBtn');
  if(!pick) return;
  if(!pick.hidden){ pick.hidden=true; return; }
  var ids=Object.keys(S.owned||{}).filter(function(id){ return S.STK[id]; });
  if(!ids.length){ gStatus('图鉴还是空的，先去抽两张再来甩',true); return; }
  pick.innerHTML=S.STICKERS.filter(function(s){ return S.owned[s.id]; }).map(function(s){
    return '<img src="'+s.file+'" data-st="'+s.id+'" title="No.'+s.id+'">';
  }).join('');
  Array.prototype.forEach.call(pick.querySelectorAll('img'),function(img){
    img.onclick=function(){ gChatSend(img.getAttribute('data-st')); };
  });
  pick.hidden=false;
}
// 表情和文字走同一个接口；成功后只把返回的 chat 塞回本地 view 再 apply，
// 不额外拉一次 state（省一个往返，也不会把别处的旧 state 覆盖回来）。
function gChatSend(sticker){
  var inp=$('gChatText'); if(!inp) return;
  if(typeof sticker!=='string') sticker='';  // 防御：事件对象等误传一律当无表情
  var text=inp.value.trim();
  if(!text&&!sticker) return;
  gPost('/api/gomoku/chat',{room:G.room,token:G.token,text:text,sticker:sticker||''},function(err,d){
    if(err){ gStatus(err,true); return; }
    inp.value='';
    var pick=$('gStickerPick'); if(pick) pick.hidden=true;
    if(G.view&&d.chat){ G.view.chat=d.chat; G.chatKey=''; gApply(G.view); }
  });
}
function gRenderChat(){
  var st=G.view, log=$('gChatLog'); if(!st||!log) return;
  var ch=st.chat||[];
  log.innerHTML=ch.length?ch.map(function(m){
    var img=m.st&&S.STK[m.st]?'<img class="g-bubble-img" src="'+S.STK[m.st].file+'" alt="表情 No.'+esc(m.st)+'">':'';
    return '<div class="g-bubble"><b>'+esc(m.n)+'</b>'+(m.t?esc(m.t):'')+img+'</div>';
  }).join(''):'<div class="g-chat-empty">还没人说话，来句场面话</div>';
  log.scrollTop=log.scrollHeight;
}

// 顶栏文案按「我有没有座位」分三态：无座位=观战，有座位看是否轮到我，over 看输赢。
// blackSeen / whiteSeen 是服务端给的「多久没心跳（秒）」，不是时间戳，不能拿去和 Date.now 比。
function gRenderTop(){
  var st=G.view, el=$('gTop'); if(!st||!el) return;
  var over=st.status==='over', txt, cls='', pres='';
  if(st.status==='waiting') txt='对手还没进来 · 把房间号甩给 TA';
  else if(over){
    if(!st.winner) txt='满盘 · 平局';
    else if(G.color&&st.winner===G.color) txt='你赢了，这把稳';
    else if(G.color) txt='你输了，再来一手？';
    else txt=(st.winner==='black'?'黑方':'白方')+'胜';
    cls=' over';
  }
  else if(!G.color) txt='观战中 · '+(st.turn==='black'?'黑方 '+st.blackName:'白方 '+(st.whiteName||'…'))+' 落子';
  else{ txt=st.turn===G.color?'轮到你落子':'等对方落子…'; cls=st.turn===G.color?' hot':''; }
  if(G.color&&(st.status==='playing'||st.status==='over')){
    var opp=G.color==='black'?'white':'black';
    var oppSeated=opp==='black'||st.whiteIn;
    var oppLeft=opp==='black'?st.blackLeft:st.whiteLeft;
    var oppSeen=opp==='black'?st.blackSeen:st.whiteSeen;
    if(oppSeated&&oppLeft>0) pres='<div class="g-presence gone">对面跑了 · 房间还留着，等 TA 回来或退出重开一间</div>';
    else if(oppSeated&&typeof oppSeen==='number'&&oppSeen>=12) pres='<div class="g-presence away">对面 '+Math.floor(oppSeen/5)*5+' 秒没动静了…</div>';
  }
  var specs=st.specs||[];
  var specline=specs.length
    ?'<div class="g-specs">'+specs.length+' 人在看：'+esc(specs.slice(0,3).join('、'))+(specs.length>3?' 等':'')+'</div>'
    :'';
  el.innerHTML='<div class="g-roomline"><span class="tag">房间</span><b class="g-code mono">'+esc(st.code)+'</b>'
    +'<button class="btn small ghost" data-g="copy">复制邀请</button></div>'
    +'<div class="g-players">'
    /* I-31②③（B 路契约）：座位 chip 挂 data-pub（seatPubAttr，pid 真值才有）、
       名字走 seatNameHtml（戴铭牌 = .np 金名）；匿名 = 死文本。 */
    +'<span class="g-p'+(st.turn==='black'&&!over?' act':'')+'"'
      +seatPubAttr({pid:st.blackPid,np:st.blackNp})+'>● '+avImg(st.blackAv,st.blackName)
      +seatNameHtml({pid:st.blackPid,np:st.blackNp,name:st.blackName||'虚位以待'})+'</span>'
    +'<span class="g-vs">对</span>'
    +'<span class="g-p'+(st.turn==='white'&&!over?' act':'')+'"'
      +seatPubAttr({pid:st.whitePid,np:st.whiteNp})+'>○ '+avImg(st.whiteAv,st.whiteName)
      +seatNameHtml({pid:st.whitePid,np:st.whiteNp,name:st.whiteName||'虚位以待'})+'</span></div>'
    +'<div class="g-turn'+cls+'">'+esc(txt)+'</div>'+specline+pres;
}
// 观战位看得到「接盘」但看不到「再来一局」：takeable 由服务端按座位空置 / 掉线超时算，
// 前端不自己推断，免得点下去 403（A-11 就是这么踩出来的）。
function gRenderActions(){
  var st=G.view, el=$('gActions'); if(!st||!el) return;
  var h='';
  // I-29 换边窗：白方二选一；不点按钮直接落子也行（服务端视作默示不换）
  if(st.status==='playing'&&st.swapOffer&&G.color==='white'){
    h+='<div style="margin-bottom:10px"><div class="hint" style="display:block">黑方刚下第 1 手。觉得这手占便宜就吃掉它改执黑，觉得一般就继续执白。</div>'
      +'<div style="display:flex;gap:10px;margin:8px 0;flex-wrap:wrap">'
      +'<button class="btn primary" data-g="swapdo">换边 · 改执黑 →</button>'
      +'<button class="btn" data-g="swapkeep">不换 · 继续执白</button></div>'
      +'<div class="hint" style="display:block;font-size:12px">直接在棋盘落子也视为「不换」。</div></div>';
  } else if(st.status==='playing'&&st.swapOffer){
    h+='<div class="hint" style="display:block;margin-bottom:10px">'+(G.color==='black'
      ?'白方正在决定要不要换边（TA 可以吃掉你这手改执黑）。'
      :'白方正在决定要不要换边。')+'</div>';
  }
  // A-11：观战者 G.token 是 spec token 恒真，原条件让观战者看见主按钮、点下去 403
  if(st.status==='over'&&G.color) h+='<button class="btn primary" data-g="rematch">再来一局 · 换先 →</button>';
  else if(st.status==='over'&&!G.color&&G.token) h+='<div class="hint">你在观战。想下场：座位空出来时用「接盘」。</div>';
  if(!G.color&&st.takeable){
    if(st.takeable.black) h+='<button class="btn primary" data-g="take" data-seat="black">接盘执黑 →</button>';
    if(st.takeable.white) h+='<button class="btn primary" data-g="take" data-seat="white">接盘执白 →</button>';
  }
  // I-31④ 投降：对局中才显示；对面跑了我先不显示（服务端同样校验，误点也过不去）
  if(st.status==='playing'&&G.color){
    var opp=G.color==='black'?'white':'black';
    var oppLeft=opp==='black'?st.blackLeft:st.whiteLeft;
    if(!oppLeft) h+='<button class="btn ghost small" data-g="resign">投降</button>';
  }
  if(G.color) h+='<button class="btn ghost small" data-g="step">退到观战</button>';
  h+='<button class="btn ghost small" data-g="exit">退出房间</button>';
  el.innerHTML=h;
}
// apply 是唯一的「服务端 → 页面」入口，且只做差量：三个指纹分别对应画布 / 顶栏+按钮 / 聊天，
// 轮询 1.5s 一拍，全量重绘既会闪也会打断正在输入的聊天框。
function gApply(st){
  if(!st) return;
  G.view=st;
  // 拍板口 17:轮到你且人不在棋盘页/标签页在后台 → 标题闪烁拉回
  var myTurn=st.status==='playing'&&G.color&&st.turn===G.color;
  if(myTurn&&!G._wasTurn&&(document.hidden||S.view!=='gomoku')) notify('轮到你落棋',true);
  G._wasTurn=myTurn;
  // 画布指纹：棋盘 / 最后一手 / 胜利连线，只有这仨变了才重绘（重绘是整块 clear）
  var boardKey=JSON.stringify([st.board,st.last,st.winline]);
  var specs=st.specs||[];
  var chromeKey=JSON.stringify([st.status,st.turn,st.whiteIn,st.blackName,st.whiteName,st.winner,
    !!st.swapOffer,!!st.swapped,   // I-29：换边窗开/关、是否已换边都要驱动重绘
    st.blackLeft>0,st.whiteLeft>0,
    st.blackSeen==null?-1:Math.floor(st.blackSeen/5),
    st.whiteSeen==null?-1:Math.floor(st.whiteSeen/5),
    specs.length,specs.slice(0,3).join('|'),
    !!(st.takeable&&st.takeable.black),!!(st.takeable&&st.takeable.white)]);
  var chatKey=JSON.stringify(st.chat||[]);
  if(boardKey!==G.key){ G.key=boardKey; gDraw(); }
  if(chatKey!==G.chatKey){ G.chatKey=chatKey; gRenderChat(); }
  if(chromeKey!==G.chromeKey){
    if(G.prevStatus==='waiting'&&st.status==='playing') gStatus('对手进来了，黑先走');
    if(G.prevStatus&&G.prevStatus!=='over'&&st.status==='over'&&S.PASS&&BOOT_REFRESH) BOOT_REFRESH(); // settle rated points（hook：boot.js 注入 passBoot，模块不反向 import）
    G.prevStatus=st.status;
    G.chromeKey=chromeKey; gRenderTop(); gRenderActions();
  }
}

// 画布按 devicePixelRatio 放大内部像素、再用 setTransform 缩回 CSS 像素，
// 于是 gDraw 里可以直接用 CSS 坐标画；边长取「容器宽 vs 560」较小值，手机不溢出。
function gSetupCanvas(){
  var cv=$('gBoard'), wrap=$('gBoardWrap'); if(!cv||!wrap) return;
  var css=Math.min(wrap.clientWidth,560);
  var dpr=window.devicePixelRatio||1;
  cv.style.width=css+'px'; cv.style.height=css+'px';
  cv.width=Math.round(css*dpr); cv.height=Math.round(css*dpr);
  G.px=css;
  G.ctx=cv.getContext('2d');
  G.ctx.setTransform(dpr,0,0,dpr,0,0);
  gDraw();
}
// 整块重绘：清屏 → 15×15 格线 → 星位 → 已有棋子 → 最后一手标记 → 胜利连线。
// 坐标口径必须与 gTap 一致（pad = 边长 × 5%，cell = (边长 − 2×pad) / 14），改一处要同改另一处。
// board 取值与服务端一致：1 = 黑（深色）、2 = 白（浅色）、0 = 空。
function gDraw(){
  var ctx=G.ctx, st=G.view; if(!ctx) return;
  var n=GSIZE, s=G.px, pad=s*0.05, cell=(s-2*pad)/(n-1), r, c, i;
  ctx.clearRect(0,0,s,s);
  /* 棋盘底：中心极淡聚光，呼应全站毛毡桌的舞台感（2026-11-16 视觉批），不抢棋子焦点。 */
  var bg=ctx.createRadialGradient(s/2,s/2,s*0.05,s/2,s/2,s*0.72);
  bg.addColorStop(0,'#16202E'); bg.addColorStop(1,'#0D131D');
  ctx.fillStyle=bg; ctx.fillRect(0,0,s,s);
  ctx.strokeStyle='rgba(156,174,194,.22)'; ctx.lineWidth=1;
  for(i=0;i<n;i++){
    ctx.beginPath(); ctx.moveTo(pad+i*cell,pad+.5); ctx.lineTo(pad+i*cell,s-pad+.5); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(pad+.5,pad+i*cell); ctx.lineTo(s-pad+.5,pad+i*cell); ctx.stroke();
  }
  ctx.strokeStyle='rgba(156,174,194,.45)';
  ctx.strokeRect(pad,pad,(n-1)*cell,(n-1)*cell);
  ctx.fillStyle='rgba(156,174,194,.55)';
  [[3,3],[3,11],[11,3],[11,11],[7,7]].forEach(function(p){
    ctx.beginPath(); ctx.arc(pad+p[1]*cell,pad+p[0]*cell,2.2,0,7); ctx.fill();
  });
  if(!st) return;
  for(r=0;r<n;r++) for(c=0;c<n;c++){
    var v=st.board[r][c]; if(!v) continue;
    var x=pad+c*cell, y=pad+r*cell, rad=cell*0.44;
    /* 棋子釉光（2026-11-16 视觉批 v3）：渐变必须用**同心圆**（圆心 = 棋子圆心）。
       坑：若把内圆中心偏到左上做高光，canvas 的双圆插值会让圆心落在 t≈0.45 处，
       fill 出来接近 #1E2735，与棋盘底 #16202E 几乎同色 —— 只剩白描边，看着像空心环。
       所以主体用同心渐变保证中心最亮，左上高光另叠一层面片。 */
    var hiX=x-rad*.32, hiY=y-rad*.36;
    var g=ctx.createRadialGradient(x,y,0,x,y,rad);
    if(v===1){
      g.addColorStop(0,'#4A5A70'); g.addColorStop(.42,'#26303E');
      g.addColorStop(.78,'#161E29'); g.addColorStop(1,'#0C121A');
    } else {
      g.addColorStop(0,'#FFFFFF'); g.addColorStop(.55,'#E9EFF7'); g.addColorStop(1,'#AEBBC9');
    }
    ctx.beginPath(); ctx.arc(x,y,rad,0,7);   /* 棋子路径必须先建，否则 fill() 填的是上一个残留路径 */
    ctx.save();
    ctx.shadowColor='rgba(0,0,0,.55)'; ctx.shadowBlur=rad*0.55;
    ctx.shadowOffsetX=rad*0.1; ctx.shadowOffsetY=rad*0.22;
    ctx.fillStyle=g; ctx.fill();
    ctx.restore();
    /* 釉面反射：左上小光斑（同心小圆，中心即光斑中心），让黑子读成漆面石子 */
    var hg=ctx.createRadialGradient(hiX,hiY,0,hiX,hiY,rad*.5);
    if(v===1){ hg.addColorStop(0,'rgba(196,214,235,.55)'); hg.addColorStop(.55,'rgba(196,214,235,.14)');
      hg.addColorStop(1,'rgba(196,214,235,0)'); }
    else { hg.addColorStop(0,'rgba(255,255,255,.85)'); hg.addColorStop(1,'rgba(255,255,255,0)'); }
    ctx.beginPath(); ctx.arc(x,y,rad,0,7); ctx.fillStyle=hg; ctx.fill();
    /* 边缘：黑子用淡白细描边勾出边界，白子用深描边压住 */
    ctx.beginPath(); ctx.arc(x,y,rad,0,7); ctx.lineWidth=1;
    ctx.strokeStyle=v===1?'rgba(190,208,228,.22)':'rgba(11,15,23,.30)';
    ctx.stroke();
  }
  if(st.last&&st.status!=='over'){
    ctx.beginPath();
    ctx.arc(pad+st.last[1]*cell,pad+st.last[0]*cell,Math.max(2.5,cell*0.15),0,7);
    ctx.fillStyle='#F2B544'; ctx.fill();
  }
  if(st.winline&&st.winline.length>1){
    var a=st.winline[0], b=st.winline[st.winline.length-1];
    ctx.strokeStyle='#F2B544'; ctx.lineWidth=Math.max(2,cell*0.09); ctx.lineCap='round';
    ctx.beginPath();
    ctx.moveTo(pad+a[1]*cell,pad+a[0]*cell); ctx.lineTo(pad+b[1]*cell,pad+b[0]*cell); ctx.stroke();
  }
}
// 手势 → 棋盘坐标：用相对画布的 CSS 像素四舍五入落到最近交叉点，越界直接丢弃。
// 本地不落子、不做乐观更新：服务端才是权威，回包再 apply（也顺手挡掉连点造出两颗子）。
function gTap(e){
  var st=G.view, cv=$('gBoard');
  if(!st||!cv) return;
  if(st.status==='waiting'){ gStatus('对手还没进来，先把房间号发出去'); return; }
  if(st.status==='over'){ gStatus('这局结束了，可以再来一局'); return; }
  if(!G.color){ gStatus('你在观战，看着就好'); return; }
  if(st.turn!==G.color){ gStatus('还没轮到你'); return; }
  var rect=cv.getBoundingClientRect();
  var s=G.px, pad=s*0.05, cell=(s-2*pad)/(GSIZE-1);
  var c=Math.round((e.clientX-rect.left-pad)/cell), r=Math.round((e.clientY-rect.top-pad)/cell);
  if(r<0||r>=GSIZE||c<0||c>=GSIZE) return;
  gStatus('');
  gPost('/api/gomoku/move',{room:G.room,token:G.token,r:r,c:c},function(err,d){
    if(err){ gStatus(err,true); return; }
    gApply(d.state);
    if(d.ptsGain){ gStatus(d.hardship?HARDSHIP_TIP:('这局拿下 +'+fmt(d.ptsGain)+' 分')); toastGrant(d.ptsGain,'五子棋',d.hardship); }
  });
}

// 1.5 秒一拍：回合制，比 ddz / mj 慢一档就够；后台标签页不发请求。
function gStartPoll(){
  gStopPoll();
  G.pollTimer=setInterval(function(){
    if(S.view!=='gomoku'||document.hidden) return;
    gFetchState(true);
  },1500);
}
function gStopPoll(){ if(G.pollTimer){ clearInterval(G.pollTimer); G.pollTimer=null; } }
// 轮询与按需刷新共用这一条：404 = 房间回收（gone）；座位颜色以服务端 you 为准并回写缓存；
// you 为空或 'spec' 说明座位已经没了，必须显式清本地 G.color，否则界面会一直喊「轮到你落子」。
function gFetchState(quiet){
  if(!G.room) return;
  var q='/api/gomoku/state?room='+encodeURIComponent(G.room)+(G.token?'&token='+encodeURIComponent(G.token):'');
  fetch(q)
    .then(function(r){
      if(r.status===404) throw {gone:true};
      return r.json();
    })
    .then(function(d){
      // seat color lives on the server (rematch swaps it): localStorage is only a cache
      if(G.token&&(d.state.you==='black'||d.state.you==='white')&&d.state.you!==G.color){
        G.color=d.state.you; gSaveSession(); G.chromeKey='';
      }
      // seat gone from under us (taken over / stepped down): drop to spectator quietly
      if(G.token&&G.color&&!d.state.you){
        G.color=null; gSaveSession(); G.chromeKey=''; G.key='';
        gStatus('你的座位被接管了，现在观战中，随时可以再接盘',true);
      }
      // 被接盘后服务端把原 token 转观战：you==='spec'（真值，上面的分支摸不到）
      // → 必须显式清本地座位态，否则界面一直「轮到你落子」、点棋盘全是 403
      if(G.token&&G.color&&d.state.you==='spec'){
        G.color=null; gSaveSession(); G.chromeKey=''; G.key='';
        gStatus('你的座位被接管了，现在观战中',true);
      }
      // spectator tag expired (SPEC_TTL / server restart): silently re-join
      if(G.room&&G.token&&!G.color&&!d.state.you){ gReSpec(); return; }
      gApply(d.state);
    })
    .catch(function(e){
      if(e&&e.gone){ gClearSession(); renderGomoku(); gStatus('上次的房间已经过期了',true); return; }
      if(!quiet) gStatus('连不上了，稍后再试',true);
    });
}


export { G, gStopPoll, gFetchState, gSetupCanvas, gBeaconLeave, gAutoJoin,
         renderGomoku, gSetBootRefresh, gSetAIEntry, gAction };

function gAutoJoin(code){
  gLoadSession();
  if(G.room===code){ renderGomoku(); return; }  // 本机会话就是这个房：直接回到对局
  if(G.room) gClearSession();                   // 在别的房里：退掉再进新房
  var name=(S.PASS&&S.PASS.authed&&S.PASS.name)?S.PASS.name:('群友'+(10+Math.floor(Math.random()*90)));
  gPost('/api/gomoku/join',{room:code,name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ renderGomoku(); gStatus('自动进房失败：'+err,true); return; }
    G.name=name;
    G.room=d.room; G.token=d.spectator?d.spec:d.token; G.color=d.spectator?null:d.color;
    gSaveSession(); renderGomoku();
    if(d.spectator) gStatus('座位满了，你在观战位，可以发言和接盘');
    else if(G.color) gStatus('已进房，你执'+(G.color==='black'?'黑':'白'));
  });
}
function gReSpec(){
  // 观战身份是 20 秒 TTL 的内存标签：去别的页/切后台/服务重启都会弄丢它。
  // 轮询发现 token 查无此人就静默重进（spec:1 保证只落观战位，不误占座位）。
  var name=G.name||('群友'+(10+Math.floor(Math.random()*90)));
  gPost('/api/gomoku/join',{room:G.room,name:name,spec:1,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err) return;  // 房间可能整个没了：留给下一轮 404 清理
    G.name=name;
    G.token=d.spectator?d.spec:d.token;
    G.color=d.spectator?null:d.color;
    gSaveSession(); G.chromeKey='';
  });
}
