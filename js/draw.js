/* draw.js — 你画我猜前端，从 boot.js 原样迁出，积分刷新由 hook 注入 */
import { $, esc, toastGrant, restoreFocusAfter } from './core.js';
import { S } from './store.js';
import { apiPost } from './http.js';
import { roomPost, roomStatus, roomPollSafe, roomTopHtml, roomPlayersHtml,
         roomLobbyHtml, roomUrlCode, presetName, loadLeaderboard, nameHtml as hname } from './room.js';

var BOOT_REFRESH=null;
function drwSetBootRefresh(fn){ BOOT_REFRESH=fn; }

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
  if(st.phase==='reveal'&&S.PASS&&!DRW.booted){ DRW.booted=true; toastGrant(st.myGain,'你画我猜',st.myHardship); if(BOOT_REFRESH) BOOT_REFRESH();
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

export { DRW, drwStopPoll, drwFetch, drwSave, drwResize, renderDraw, drwSetBootRefresh };
