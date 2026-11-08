/* lianli.js — 连连看前端（2~4 人限时计分，随 ddz.js 拆分模式新增）
 * 依赖：core.js（$/esc/toastGrant）、store.js（S）、room.js（房壳全套）
 * 本文件最容易踩的坑：
 *  ① 轮询每 1000ms 整块重建棋盘——选中态不落本地，全部以服务端 state.sel 为准
 *     （服务端权威 + 棋盘全量同步），本地只做 busy 锁防连点；
 *  ② 点击走 document 级委托（棋盘每秒重建，逐块 onclick 会在重建瞬间丢目标）；
 *  ③ LL_ICON 图案表、LL_TOTAL 整局秒数必须和 gq/games/lianli.py 顶部常量对齐，
 *     那边只存图案 id（0..15），这边负责贴脸；改要两边同改。 */
import { $, esc, toastGrant } from './core.js';
import { S } from './store.js';
import { roomPollSafe, roomPost, roomStatus, roomUrlCode, roomLobbyHtml, roomTopHtml,
         avImg, seatNameHtml, presetName, awayAbandon } from './room.js';

// view 是最近一次 /api/lianli/state 的原样 state（权威态）；
// busy=点击请求在途（防并发连点）；lastKey=已播过连线动画的 last.id（防每秒重播）。
var LL={room:null,token:null,view:null,poll:null,key:'',busy:false,gainToasted:false,lastKey:0};
var LL_TOTAL=180;   // 整局限时（秒），与 lianli.py 的 LL_GAME_SECS 对齐；只用于倒计时条比例
var LL_ICON=['🍎','🍊','🍋','🍉','🍇','🍓','🍒','🍍','🦊','🐱','🐼','🐰','🌟','⚡','🎲','🍀'];

function lianliStopPoll(){ if(LL.poll){ clearInterval(LL.poll); LL.poll=null; } }
// 会话落盘（localStorage 'gq-lianli'）：只存房号 + token，刷新页面坐着不丢。
function lianliSave(){ try{ localStorage.setItem('gq-lianli',JSON.stringify({room:LL.room,token:LL.token})); }catch(e){} }
function lianliLoad(){ var s=null; try{ s=JSON.parse(localStorage.getItem('gq-lianli')||'null'); }catch(e){} LL.room=(s&&s.room)||null; LL.token=(s&&s.token)||null; }

// 统一走 roomPollSafe：HTTP 404 = 房间被回收或过期，属正常终态，不当网络错误重试。
function lianliFetch(){
  roomPollSafe('/api/lianli/state?room='+encodeURIComponent(LL.room)+'&token='+encodeURIComponent(LL.token||''),function(d,gone){
    if(gone){ LL.room=null;LL.token=null;lianliSave();renderLianli();roomStatus('lianliStatus','上次的房间已经过期了',true); return; }
    if(d&&d.state) lianliApply(d.state);
  });
}
// 1 秒一拍：回合 20 秒、整局 180 秒，慢一拍就会出现「已经超时、界面还写着能点」。
function lianliStartPoll(){
  lianliStopPoll();
  LL.poll=setInterval(function(){
    if(S.view!=='lianli'||document.hidden) return;
    lianliFetch();
  },1000);
}
// apply 只做两件事：存权威 state、补一次性副作用（结算弹分）；DOM 重建全交 lianliRender。
function lianliApply(st){
  LL.view=st;
  if(st.status==='over'){
    if(st.myGain!=null&&st.myGain!==0&&!LL.gainToasted){ LL.gainToasted=true; toastGrant(st.myGain,'连连看',st.myHardship); }
  } else if(LL.gainToasted){ LL.gainToasted=false; }
  // 状态指纹（2026-11-08 E2E 实测抓到竞态）：只在棋盘/选中/消除/分数/回合这些真变化时
  // 才整块重建 DOM——1 秒一次的全量重建会把「正落在旧节点上的点击」吞掉（事件派发到
  // 已脱离文档树的元素上，document 委托收不到）。倒计时秒数不进指纹：没变化时只原地
  // 刷新两条计时条，不全量重绘。
  var key=JSON.stringify([st.status,st.gameNo,st.grid,st.sel,st.last,
    st.players.map(function(p){ return [p.score,p.here,p.left,p.isTurn]; }),
    st.turnName,st.log,st.standings||null,st.winners||null,
    st.you?st.you.score:null,st.you?st.you.isTurn:null]);
  if(key===LL.key){ llTimersPatch(st); return; }
  LL.key=key;
  lianliRender();
}
// 只刷两条计时条（整局/回合），不动棋盘 DOM。
function llTimersPatch(st){
  var host=$('lianliGame'); if(!host) return;
  var turnSecs=llSec(st,st.turnEndsAt), totalSecs=llSec(st,st.endsAt);
  var bars=host.querySelectorAll('.ll-bar>i'), nums=host.querySelectorAll('.ll-timer .mono');
  if(bars.length<2||nums.length<2) return;
  bars[0].style.width=(totalSecs!=null?Math.max(0,Math.min(100,Math.round(totalSecs*100/LL_TOTAL))):0)+'%';
  bars[1].style.width=(turnSecs!=null?Math.max(0,Math.round(turnSecs*100/20)):0)+'%';
  nums[0].textContent=(totalSecs!=null?totalSecs+'s':'—');
  nums[1].textContent=(turnSecs!=null?turnSecs+'s':'—');
}
// 剩余秒数用「服务端截止时刻 − 服务端当前时刻」算：两个数来自同一份 state，本地时钟不参与。
function llSec(st,ms){ return ms?Math.max(0,Math.ceil((ms-st.serverNow)/1000)):null; }

/* ---------- 渲染 ---------- */
function llSeatChips(st){
  var top=Math.max.apply(null,[0].concat(st.players.map(function(p){ return p.score||0; })));
  return '<div class="rchips">'+st.players.map(function(p){
    var bits=[];
    if(p.isTurn) bits.push('手中');
    if(top>0&&p.score===top) bits.push('👑领先');
    return '<span class="rchip'+(p.left?' dead':(p.here?'':' off'))+'">'
      +(p.here?'':'<i></i>')+avImg(p.av,p.name)+seatNameHtml(p)
      +'<b style="font-weight:600">· '+(p.score||0)+' 分</b>'
      +(bits.length?'<b style="font-weight:600">· '+bits.join(' · ')+'</b>':'')+'</span>';
  }).join('')+'</div>';
}
// 连线动画：把服务端下发的拐点序列画成 SVG 折线。棋盘坐标含外圈空边（r/c 可为 0 或 rows+1），
// viewBox 外扩半格，overflow:visible 保证借外圈的线不被裁掉。
function llPathSvg(st){
  var last=st.last;
  if(!last||!last.pts||last.pts.length<2) return '';
  var P=last.pts.map(function(p){ return (p[1]-0.5)+','+(p[0]-0.5); }).join(' ');
  var anim=(LL.lastKey!==last.id)?' anim':'';
  LL.lastKey=last.id;
  return '<svg class="ll-path'+anim+'" viewBox="-0.5 -0.5 '+(st.cols+1)+' '+(st.rows+1)+'" preserveAspectRatio="none" aria-hidden="true">'
    +'<polyline points="'+P+'" vector-effect="non-scaling-stroke"/></svg>';
}
function llBoardHtml(st){
  var cells='';
  for(var r=1;r<=st.rows;r++){
    for(var c=1;c<=st.cols;c++){
      var v=(st.grid&&st.grid[r])?st.grid[r][c]:null;
      if(v===null||v===undefined){ cells+='<span class="ll-cell ll-hole"></span>'; continue; }
      var isSel=!!(st.sel&&st.sel[0]===r&&st.sel[1]===c);
      cells+='<button type="button" class="ll-cell ll-tile ll-p'+(v%8)+(isSel?' sel':'')
        +'" data-r="'+r+'" data-c="'+c+'">'+esc(LL_ICON[v%LL_ICON.length])+'</button>';
    }
  }
  return '<div class="ll-board-wrap"><div class="ll-board" style="grid-template-columns:repeat('+st.cols+',1fr)">'+cells+'</div>'+llPathSvg(st)+'</div>';
}
function llLogHtml(log){
  var L=(log||[]).slice(-6).reverse();
  if(!L.length) return '';
  return '<div class="tbl-log"><div class="tbl-log-h">本局战报</div>'
    +'<div class="tbl-log-grid">'+L.map(function(l){
      return '<div class="log-item"><span class="log-dot"></span><span>'+esc(l)+'</span></div>'; }).join('')+'</div></div>';
}
// render 只吃 LL.view，本身不发请求；所有行动都是「roomPost 上行，回调拿新 state 再 apply」。
function lianliRender(){
  var st=LL.view, p=$('lianliPanel');
  if(!st||!p) return;
  var host=$('lianliGame');
  var myTurn=!!(st.you&&st.you.isTurn);
  var turnSecs=llSec(st,st.turnEndsAt);
  var totalSecs=llSec(st,st.endsAt);
  var html=roomTopHtml('lianli',st)+llSeatChips(st);
  if(st.status==='playing'){
    var totalPct=Math.max(0,Math.min(100,Math.round((totalSecs||0)*100/LL_TOTAL)));
    html+='<div class="ll-timers">'
      +'<div class="ll-timer"><span class="ll-timer-k">整局</span>'
      +'<span class="ll-bar"><i style="width:'+totalPct+'%"></i></span><b class="mono">'+(totalSecs!=null?totalSecs+'s':'—')+'</b></div>'
      +'<div class="ll-timer"><span class="ll-timer-k">回合</span>'
      +'<span class="ll-bar turn'+(myTurn?' mine':'')+'"><i style="width:'+(turnSecs!=null?Math.round(turnSecs*100/20):0)+'%"></i></span>'
      +'<b class="mono">'+(turnSecs!=null?turnSecs+'s':'—')+'</b></div></div>'
      +'<div class="hint" style="display:block;margin:2px 0 8px">'
      +(myTurn?'<b>轮到你了</b>：点两块相同图案，连线最多 2 个拐点即可消除，+10 分。'
              :'等 <b>'+esc(st.turnName||'')+'</b> 操作 · 剩余 '+esc(String(st.remaining))+' 块'
                +((st.you)?' · 你的分数 '+esc(String(st.you.score||0)):''))
      +'</div>'
      +llBoardHtml(st)
      +(st.you?'':'<div class="hint" style="display:block;margin-top:8px">观战中：满 4 人进来的自动观战，出局等下一局可以坐下。</div>');
  } else if(st.status==='over'){
    var sgs=st.standings||[];
    html+='<div class="solo-result" style="text-align:left"><div class="tag">GAME OVER · '+(st.winners&&st.winners.length?('🏆 '+st.winners.map(esc).join('、')+' 胜'):'无人得分')+'</div>'
      +sgs.map(function(s){ return '<div class="d-item"><b>'+esc(s.name)+'</b> 第 '+s.rank+' 名 · '+s.score+' 分'+(s.win?' 🏆':'')+'</div>'; }).join('')
      +(st.you&&st.myGain?'<div class="hint" style="display:block;margin-top:6px">站内积分 +'+st.myGain+'</div>':'')
      +((st.host)?'<div class="g-actions" style="margin-top:14px;justify-content:flex-start"><button class="btn primary" data-llact="start">再来一局 →</button></div>'
                 :'<div class="hint" style="margin-top:10px;display:block">等房主开下一局</div>')
      +'</div>';
  } else {
    // lobby：座位条 + 房主开局按钮
    if(st.host&&st.players.length>=2){
      html+='<div class="g-actions" style="justify-content:flex-start;margin:14px 0"><button class="btn primary" data-llact="start">开局 →</button></div>';
    } else if(st.host){
      html+='<div class="hint" style="display:block;margin:14px 0">连连看 2~4 人开局，还差 '+(2-st.players.length)+' 位。甩房号给群友。</div>'
        +'<div class="g-actions" style="justify-content:flex-start;margin-bottom:14px"><button class="btn" data-llact="start" disabled>开局（人不够）</button></div>';
    } else {
      html+='<div class="hint" style="display:block;margin:14px 0">等房主开局（2~4 人都能开）。</div>';
    }
  }
  html+=llLogHtml(st.log)
    +'<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-llact="exit">退出房间</button></div>';
  host.innerHTML=html;
  lianliBindShell();
}
// 每次 innerHTML 重建后重跑；一律 onclick 直接赋值（可重复执行），点击方块的全局委托在模块顶层。
function lianliBindShell(){
  Array.prototype.forEach.call(document.querySelectorAll('[data-llact]'),function(b){
    var act=b.getAttribute('data-llact');
    b.onclick=function(){
      if(act==='start'){
        roomPost('/api/lianli/start',{room:LL.room,token:LL.token},function(err,d){
          if(err) roomStatus('lianliStatus',err,true); else if(d.state) lianliApply(d.state); });
      } else if(act==='exit'){
        // active 离场立即生效（对局中座位被跳过）；刷新回来凭 localStorage 的 token 还能续座
        roomPost('/api/room/leave',{game:'lianli',room:LL.room,token:LL.token},function(){});
        awayAbandon('lianli',LL.room);
        LL.room=null;LL.token=null;LL.view=null;LL.sel=null;lianliSave();renderLianli();
      }
    };
  });
}
// 点方块：全局委托。三层防并发——busy 在途锁、服务端回合校验、再点同一块=取消选择（幂等）。
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  var tile=e.target.closest('.ll-tile');
  if(!tile) return;
  if(S.view!=='lianli'||LL.busy) return;
  var st=LL.view;
  if(!st||st.status!=='playing'||!(st.you&&st.you.isTurn)) return;
  var r=parseInt(tile.getAttribute('data-r'),10), c=parseInt(tile.getAttribute('data-c'),10);
  if(isNaN(r)||isNaN(c)) return;
  LL.busy=true;
  roomPost('/api/lianli/click',{room:LL.room,token:LL.token,r:r,c:c},function(err,d){
    LL.busy=false;
    if(err){ roomStatus('lianliStatus',err,true); lianliRender(); return; }  // 被拒：回滚到权威态
    if(d.state) lianliApply(d.state);
  });
});
function lianliCreate(){
  var name=$('lianliName').value.trim();
  if(!name){ roomStatus('lianliStatus','先起个名',true); return; }
  roomPost('/api/lianli/create',{name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('lianliStatus',err,true); return; }
    LL.room=d.room; LL.token=d.token; LL.gainToasted=false; LL.lastKey=0; lianliSave();
    awayAbandon('lianli'); renderLianli();
  });
}
function lianliJoin(){
  var name=$('lianliName').value.trim(), code=$('lianliCode').value.trim();
  if(!name){ roomStatus('lianliStatus','先起个名',true); return; }
  if(!/^\d{4}$/.test(code)){ roomStatus('lianliStatus','房间号是 4 位数字',true); return; }
  roomPost('/api/lianli/join',{room:code,name:name,token:LL.token||'',pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('lianliStatus',err,true); return; }
    // 观战响应不带 token：别把 undefined 存盘（I-07 同款坑）
    LL.room=d.room; LL.token=d.token||null; LL.gainToasted=false; LL.lastKey=0; lianliSave(); renderLianli();
    if(d.spectator) roomStatus('lianliStatus','房满了，你现在是观战位；有人退出后重新进房就能坐下');
    else awayAbandon('lianli',d.room);
  });
}
// 进房/回大厅唯一入口（boot.js showView 与邀请自动进房都调它）。
function renderLianli(){
  var p=$('lianliPanel');
  lianliLoad(); lianliStopPoll(); LL.key=''; LL.busy=false;
  var q=roomUrlCode('lianli');
  if(!LL.room){
    p.innerHTML=roomLobbyHtml({title:'连连看',pfx:'lianli',
      sub:'2~4 人限时连线：轮流点两块相同图案，连线最多 2 个拐点即消除，每对 +10 分；整局 180 秒，分高者胜。回合 20 秒超时自动过人，死局自动洗牌；对局中没满员随时能中途加入。',
      urlCode:q});
    $('lianliCreate').onclick=lianliCreate; $('lianliJoin').onclick=lianliJoin;
    if(q) $('lianliCode').value=q;
    if(presetName()) $('lianliName').value=presetName();
    return;
  }
  // 报错条放牌桌前面：拼在 #lianliGame 之后手机上报错在两屏开外（ddz 同款）
  p.innerHTML='<div class="composer-status" id="lianliStatus"></div><div id="lianliGame"></div>';
  lianliFetch();
  lianliStartPoll();
}
export { LL, lianliStopPoll, lianliFetch, renderLianli, lianliSave };
