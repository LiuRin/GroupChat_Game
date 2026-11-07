/* spy.js — 谁是卧底前端（前端拆分步 5 第四个游戏，A 路）
 * 从 boot.js 逐字迁出（2026-11-07）：会话/轮询/渲染/投票委托/开房进房。
 * 唯一非逐字处：结算后 passBoot() 改走 BOOT_REFRESH hook（boot.js spySetBootRefresh 注入），
 * 同 js/gomoku.js 先例——boot.js 已 import 本文件，反向 import 会成环。
 * 依赖：core.js（$/esc/toastPts）、store.js（S）、room.js（房壳全套 + seatPubAttr/seatNameHtml） */
import { $, esc, toastPts, restoreFocusAfter } from './core.js';
import { S } from './store.js';
import { roomPost, roomStatus, roomPollSafe, roomTopHtml, roomLobbyHtml, roomUrlCode,
         loadLeaderboard, presetName, seatPubAttr, seatNameHtml, avImg } from './room.js';

var BOOT_REFRESH=null;  // 结算后刷新顶栏积分，boot.js 注入 passBoot
function spySetBootRefresh(fn){ BOOT_REFRESH=fn||null; }

/* ---------- spy ---------- */
var SPY={room:null,token:null,view:null,poll:null,key:''};
function spyStopPoll(){ if(SPY.poll){ clearInterval(SPY.poll); SPY.poll=null; } }
function spySave(){ try{ localStorage.setItem('gq-spy',JSON.stringify({room:SPY.room,token:SPY.token})); }catch(e){} }
function spyLoad(){ var s=null; try{ s=JSON.parse(localStorage.getItem('gq-spy')||'null'); }catch(e){} SPY.room=(s&&s.room)||null; SPY.token=(s&&s.token)||null; }
function spyFetch(quiet){
  roomPollSafe('/api/spy/state?room='+encodeURIComponent(SPY.room)+'&token='+encodeURIComponent(SPY.token||''),function(d,gone){
    if(gone){ SPY.room=null;SPY.token=null;spySave();renderSpy();roomStatus('spyStatus','上次的房间已经过期了',true); return; }
    if(d) spyApply(d.state);
  },quiet);
}
function spyStartPoll(){
  spyStopPoll();
  SPY.poll=setInterval(function(){
    if(S.view!=='spy'||document.hidden) return;
    spyFetch(true);
  },2000);
}
function spyApply(st){
  SPY.view=st;
  var descN=Object.keys(st.desc||{}).length;
  var key=JSON.stringify([st.status,st.phase,st.round,st.winner,descN,
    st.players.map(function(p){ return (p.submitted===true)+(p.voted===true)+(p.alive?'a':'d'); }).join(''),
    st.log.length,st.desc]);
  if(key===SPY.key) return;
  SPY.key=key;
  spyRender();
  if(st.status==='over'&&S.PASS&&!SPY.booted){ SPY.booted=true; toastPts(st.myGain,'卧底结算'); if(BOOT_REFRESH) BOOT_REFRESH(); }
  if(st.status!=='over') SPY.booted=false;
}
function spyRender(){
  var st=SPY.view, p=$('spyPanel');
  if(!st||!p) return;
  var keepText=$('spyText')?$('spyText').value:null;
  var over=st.status==='over', playing=st.status==='playing';
  var phaseTxt=over?'对局结束':(st.phase==='describe'?'第 '+st.round+' 轮 · 各写一句描述':'第 '+st.round+' 轮 · 投票中');
  var html=roomTopHtml('spy',st)
    +'<div class="g-turn">'+esc(phaseTxt)+'</div>'
    +st.players.map(function(x){
      var c=(x.here?'':'off')+(x.alive?'':' dead');
      var mark='';
      if(playing&&st.phase==='describe'&&x.alive) mark=x.submitted?'（已交）':'（未交）';
      else if(playing&&st.phase==='vote'&&x.alive) mark=x.missed?'（上轮未提交）':(x.voted?'（已投）':'');
      return '<span class="rchip '+c+'"'+seatPubAttr(x)+'>'+avImg(x.av,x.name)+seatNameHtml(x)+mark+'</span>';
    }).join('');
  if(!playing){
    if(over){
      html+='<div class="wcard"><b>'+(st.winner==='spy'?'卧底获胜':(st.winner==='civilian'?'平民获胜':'人数不足，本局解散（不计积分）'))+'</b>'
        +'<span class="wrole">'+st.players.map(function(x){ return esc(x.name)+(x.role==='spy'?'（卧底）':'（平民）'); }).join(' · ')+'</span></div>';
      if(st.host) html+='<div class="g-actions" style="justify-content:flex-start;margin-bottom:14px"><button class="btn primary" data-sact="again">再来一局（重新发词）→</button></div>';
    } else {
      html+='<div class="hint" style="margin-bottom:14px">等房主发词。人数到 4 就能开（3 人局一票定局，已经禁了）。</div>';
      if(st.host) html+='<div class="g-actions" style="justify-content:flex-start;margin-bottom:14px"><button class="btn primary" data-sact="start">发词开局 →</button></div>';
    }
  } else {
    if(st.you&&!st.you.alive) html+='<div class="wcard"><b>你出局了</b><span class="wrole">你的词是「'+esc(st.you.word||'?')+'」· 现在看戏，别剧透</span></div>';
    else if(st.you) html+='<div class="wcard"><b>'+esc(st.you.word||'?')+'</b><span class="wrole">照着这个词描述，别写出来；说辞不能和任何人之前说过的重复。你自己也不知道是不是卧底——大家都在猜。</span></div>';
    if(st.phase==='describe'){
      var mineSubmitted=st.you&&st.players.filter(function(x){ return x.mine; })[0];
      if(!st.you||!st.you.alive){ /* spectating */ }
      else if(mineSubmitted&&mineSubmitted.submitted){ html+='<div class="hint" style="margin-bottom:14px">已提交，等其他人交齐就一起亮。</div>'; }
      else html+='<div class="g-form-row" style="max-width:430px;margin-bottom:14px"><input id="spyText" maxlength="40" placeholder="一句话描述你的词（40 字内）"><button class="btn primary" data-sact="describe">交</button></div>';
      var cd=st.deadline?Math.max(0,Math.ceil((st.deadline-st.serverNow)/1000)):0;
      html+='<div class="hint" style="margin-bottom:10px">交齐 '+descCount(st)+'/全员 后同时亮出。'
        +(cd?('⏱ <span id="spyCd">'+cd+'s</span> 后没交的标「未提交」并直接开投。'):'')+'</div>';
      if(st.host){
        var idleD=st.players.filter(function(x){ return x.alive&&!x.submitted; });
        if(idleD.length) html+='<div class="rchips">'+idleD.map(function(x){
          return '<button class="rchip" data-sskip="'+x.num+'">替 '+esc(x.name)+' 跳过</button>';
        }).join('')+'</div>';
      }
    }
    if(st.desc&&st.desc.length&&(st.revealed||st.phase==='vote'||over)){
      html+='<div class="d-list">'+st.desc.map(function(d){
        return '<div class="d-item'+(d.mine?' mine':'')+'"><b>'+esc(d.name)+'</b>'+esc(d.text||'（跳过了）')+'</div>';
      }).join('')+'</div>';
    }
    if(st.phase==='vote'){
      var voted=st.you&&(st.players.filter(function(x){ return x.mine; })[0]||{}).voted;
      html+='<div class="hint" style="margin-bottom:8px">投一个你觉得像卧底的；交齐 '+voteCount(st)+'/全员 开票。'+(st.host?' 有人卡住可以跳过。':'')+'</div>';
      if(st.you&&st.you.alive&&!voted){
        html+='<div class="rchips">'+st.players.filter(function(x){ return x.alive&&!x.left&&!x.mine; }).map(function(x){
          return '<button class="rchip" data-svote="'+x.num+'">投 '+esc(x.name)+'</button>';
        }).join('')+'<button class="rchip" data-svote="abstain">弃票</button></div>';
      }
      if(st.host){
        var idle=st.players.filter(function(x){ return x.alive&&!x.voted&&!x.mine; });
        if(idle.length) html+='<div class="rchips">'+idle.map(function(x){
          return '<button class="rchip" data-sskip="'+x.num+'">跳过 '+esc(x.name)+'</button>';
        }).join('')+'</div>';
      }
    }
    if(st.log&&st.log.length) html+='<div class="d-list">'+st.log.map(function(l){ return '<div class="d-item">'+esc(l)+'</div>'; }).join('')+'</div>';
  }
  html+='<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-sact="exit">退出房间</button></div>';
  // A-03:整壳重建包焦点保持——他人交稿触发重渲染时,描述框焦点/软键盘不丢
  restoreFocusAfter(p, function(){ p.innerHTML=html; });
  if(keepText!==null&&$('spyText')) $('spyText').value=keepText;
}
/* A-03(spy):描述期倒计时原来只在重渲染时算一次,「⏱ 90s」永远不动像坏了。
   独立 span + 500ms 只改这一个节点,不触发整壳重建 */
setInterval(function(){
  var st=SPY.view, el=$('spyCd');
  if(!st||!el||st.status!=='playing'||st.phase!=='describe') return;
  var cd=st.deadline?Math.max(0,Math.ceil((st.deadline-st.serverNow)/1000)):0;
  el.textContent=cd+'s';
},500);
function descCount(st){ return st.players.filter(function(x){ return x.alive&&x.submitted; }).length; }
function voteCount(st){
  var alive=st.players.filter(function(x){ return x.alive; }).length;
  var voted=0;
  st.players.forEach(function(x){ if(x.voted) voted+=1; });
  return Math.min(voted,alive)+'/'+alive;
}
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  var a=e.target.closest('[data-sact]');
  if(a){
    var act=a.getAttribute('data-sact');
    if(act==='start'||act==='again') roomPost('/api/spy/'+act,{room:SPY.room,token:SPY.token},function(err,d){ if(err) roomStatus('spyStatus',err,true); });
    else if(act==='describe'){
      var t=$('spyText')?$('spyText').value.trim():'';
      roomPost('/api/spy/describe',{room:SPY.room,token:SPY.token,text:t},function(err,d){ if(err) roomStatus('spyStatus',err,true); });
    }
    else if(act==='exit'){ roomPost('/api/room/leave',{game:'spy',room:SPY.room,token:SPY.token},function(){}); SPY.room=null;SPY.token=null;spySave();renderSpy(); }
    return;
  }
  var sv=e.target.closest('[data-svote]');
  if(sv){
    var raw=sv.getAttribute('data-svote');
    roomPost('/api/spy/vote',{room:SPY.room,token:SPY.token,target:raw==='abstain'?'abstain':parseInt(raw,10)},function(err,d){ if(err) roomStatus('spyStatus',err,true); });
    return;
  }
  var sk=e.target.closest('[data-sskip]');
  if(sk){
    roomPost('/api/spy/skip',{room:SPY.room,token:SPY.token,target:parseInt(sk.getAttribute('data-sskip'),10)},function(err,d){ if(err) roomStatus('spyStatus',err,true); });
  }
});
function renderSpy(){
  var p=$('spyPanel');
  spyLoad(); spyStopPoll(); SPY.key='';
  var q=roomUrlCode('spy');
  if(!SPY.room){
    p.innerHTML=roomLobbyHtml({title:'谁是卧底',pfx:'spy',
      sub:'4-8 人。每人领一个词，只有卧底的词不一样：一句话描述它，然后投票揪人。平民揪对卧底获胜，卧底活到最后获胜。',
      urlCode:q, lb:{rows:'spyRows',title:'卧底段位榜',sub:'生涯胜场'}});
    $('spyCreate').onclick=spyCreate; $('spyJoin').onclick=spyJoin;
    if(q) $('spyCode').value=q;
    if(presetName()) $('spyName').value=presetName();
    loadLeaderboard('spy','spyRows',function(x){
      return '<div class="d-item"><b>'+esc(x.name)+'</b>'+x.wins+' 胜 · '+esc(x.tier)+'</div>';
    });
    return;
  }
  p.innerHTML='<div id="spyGame"></div><div class="composer-status" id="spyStatus"></div>';
  spyFetch();
  spyStartPoll();
}
function spyCreate(){
  var name=$('spyName').value.trim();
  if(!name){ roomStatus('spyStatus','先起个名',true); return; }
  roomPost('/api/spy/create',{name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('spyStatus',err,true); return; }
    SPY.room=d.room; SPY.token=d.token; spySave(); renderSpy();
  });
}
function spyJoin(){
  var name=$('spyName').value.trim(), code=$('spyCode').value.trim();
  if(!name){ roomStatus('spyStatus','先起个名',true); return; }
  if(!/^\d{4}$/.test(code)){ roomStatus('spyStatus','房间号是 4 位数字',true); return; }
  roomPost('/api/spy/join',{room:code,name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('spyStatus',err,true); return; }
    SPY.room=d.room; SPY.token=d.token; spySave(); renderSpy();
    if(d.spectator) roomStatus('spyStatus','局已经开了或人满了，你现在是观战位');
  });
}


export { SPY, spyStopPoll, spyFetch, renderSpy, spySave, spySetBootRefresh };
