/* boot.js — 应用主体：视图路由 + 各功能/游戏逻辑（前端拆分 0–3 步后的形状）
 * 原始内容 = index.html 内联脚本逐字迁入（2026-11-06）；
 * 步 1-2 抽出 core.js/http.js，步 3 共享状态收编 store.js（S.xxx，415 处限定替换）。
 * 施工图与坑清单见 docs/PLAN-frontend-split.md */

import { S } from './store.js';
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
healGateCode();

/* ---------- 基础工具（第 1 步迁至 js/core.js） / 请求层（第 2 步迁至 js/http.js） ---------- */
import { $, esc, pad, toast, toastPts } from './core.js';
import { gjson, apiPost, setKinv, getKinv, healGateCode } from './http.js';

function poolOf(lane){ return S.TYPES.filter(function(t){ return t.lane===lane; }); }
function byId(id){ return S.TYPES.filter(function(t){ return t.id===id; })[0]; }

/* ---------- navigation ---------- */
function mountComposer(where){
  var c=$('composer'), target=$(where+'Composer');
  c.hidden=false;
  if(c.parentNode!==target) target.appendChild(c);
  $('composerNote').textContent = where==='home'
    ? '不带角色认领的话，会直接出现在下面'
    : '认领了角色的话，会归到下面对应的类型里';
  renderClaimChip();
}
function showView(v){
  var prev=S.view; S.view=v;
  if(prev!==v) soloAbandon(prev);
  if(v!=='gomoku') gStopPoll();
  if(v!=='spy') spyStopPoll();
  if(v!=='draw') drwStopPoll();
  if(v!=='duel') dulStopPoll();
  if(v!=='ddz') ddzStopPoll();
  if(v!=='mj') mjStopPoll();
  if(v!=='seq') seqStop();
  S.VIEWS.forEach(function(k){
    var el=$('view-'+k);
    el.hidden=(k!==v);
    if(k===v){ el.style.animation='none'; void el.offsetWidth; el.style.animation=''; }
  });
  if(v==='home'){ mountComposer('home'); renderFeed(); renderPtsBoard(); renderMyCard(); fetchReports(); }
  else if(v==='board'){ mountComposer('board'); loadBoard(); }
  else if(v==='reaction'){ loadScores(); loadLeaderboard('rx','rxCareerRows',function(x){
    return '<div class="d-item"><b>'+esc(x.name)+'</b>最快 '+x.ms+' ms · '+esc(x.tier)+'</div>';
  }); }
  else if(v==='gacha'){ renderDex(); loadLeaderboard('luck','luckRows',function(x){
    return '<div class="d-item"><b>'+esc(x.name)+'</b>'+x.n+' 抽 '+x.ssr+' SSR · 欧气指数 '+x.idx+'</div>';
  }); }
  else if(v==='gomoku') renderGomoku();
  else if(v==='spy') renderSpy();
  else if(v==='draw') renderDraw();
  else if(v==='duel') renderDuel();
  else if(v==='seq'){ seqStop(); renderSeq(); }
  else if(v==='chimp') renderChimp();
  else if(v==='num') renderNum();
  else if(v==='mines') renderMines();
  else if(v==='hb') renderHb();
  else if(v==='ddz') renderDdz();
  else if(v==='mj') renderMj();
  else if(v==='profile') renderProfile();
  window.scrollTo({top:0,behavior:'smooth'});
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
  else if(S.view==='mj'&&MJ.room) mjFetch();
});
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  if(e.target.id==='typeModal'){ closeTypeDetail(); return; }
  if(e.target.id==='pubModal'){ $('pubModal').hidden=true; return; }
  var pb=e.target.closest('[data-pub]');
  if(pb){ showPub(pb.getAttribute('data-pub')); return; }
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
function closeTypeDetail(){ $('typeModal').hidden=true; }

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
  // 署名：带 pid 的可点开公开档案，匿名/无主的是死文本
  cls = cls || 'msg-by';
  if(x.pid) return '<span class="'+cls+' pub" data-pub="'+esc(x.pid)+'">'+esc(x.name||'无名氏')+'</span>';
  return '<span class="'+cls+'">'+esc(x.name||'无名氏')+'</span>';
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
function quizHome(){
  $('quizMain').innerHTML='<div class="section-title">'+S.QS.length+' 道题，凭本能选</div>'
    +'<p class="section-sub">全是群里真发生过的事。凭第一反应选，测完出一张「群友特征卡」——只描述特征，不点真名；想跨设备带着战绩就登录，不登录也能测。</p>'
    +'<div class="rules"><span>不登录也能测</span><span>不点真名</span><span>结果存在通行证</span><span>可以重测</span></div>'
    +'<button class="btn primary big" id="quizStart">开始 →</button>';
  $('quizStart').onclick=function(){
    S.idx=0; S.results={}; S.quizAnswers=[]; S.TYPES.forEach(function(t){ S.scores[t.id]=0; });
    S.lastByLane={main:null}; renderQuestion();
  };
}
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
      if(S.idx<S.QS.length) renderQuestion(); else renderResult();
    };
  });
}
function grade(lane){
  var pool=poolOf(lane), best=0, winners=[];
  pool.forEach(function(t){ if(S.scores[t.id]>best) best=S.scores[t.id]; });
  pool.forEach(function(t){ if(S.scores[t.id]===best) winners.push(t.id); });
  var last=S.lastByLane[lane];
  if(winners.length>1&&last&&winners.indexOf(last)>=0) return last;
  return winners[0];
}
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
    +'<button class="btn small" id="claim-'+lane+'">去留言区猜 →</button></div>'
    +'<div class="rc-tools"><button class="btn ghost" data-type="'+t.id+'">看这个类型的说明 ?</button>'
    +'<button class="btn ghost" id="hide-'+lane+'">'+(hidden?'已收起这张速写':'收起这张速写')+'</button></div>'
    +'</div>';
}
function renderResult(){
  S.LANES.forEach(function(lane){ S.results[lane]=grade(lane); });
  var a=byId(S.results.main);
  $('quizMain').innerHTML='<div class="rc-label" style="margin-bottom:16px">测出来了 / 你的群友特征卡</div>'
    +renderCard(a,'main')
    +'<div class="result-actions"><button class="btn primary" id="again">好像不太像我 · 重测</button>'
    +'<button class="btn" id="copyResult">复制结果文案</button>'
    +'<button class="btn" id="triviaGo">彩蛋：群史认证 · '+S.TRIVIA.length+' 题 →</button></div>'
    +'<div id="triviaMount"></div>'
    +'<div class="q-foot">卡只描述特征，不点真名。「收起」只作用于这一张，不需要说明理由。</div>';
  $('again').onclick=quizHome;
  if(S.PASS&&S.quizAnswers.length===S.QS.length){
    apiPost('/api/quiz/done',{pass:S.PASS.id,sig:S.PASS.sig,answers:S.quizAnswers})
      .then(function(r){ return r.json(); })
      .then(function(d){
        if(d.ok&&d.gain){
          ptsSet(d.pts);
          toastPts(d.gain,'群内小测');
          var foot=$('quizMain').querySelector('.q-foot');
          if(foot) foot.innerHTML='测完 <b class="mono">+'+d.gain+' 分</b>入账，下周再测还有。';
        }
      }).catch(function(){});
  }
  $('copyResult').onclick=function(){
    var txt='【群内小测】'+a.name+'\n'+a.flair+'\n30 天限定 · 不点真名';
    var btn=this;
    if(navigator.clipboard&&navigator.clipboard.writeText){
      navigator.clipboard.writeText(txt).then(function(){ btn.textContent='已复制 ✓'; },function(){ btn.textContent='复制失败，截图吧'; });
    } else btn.textContent='复制失败，截图吧';
  };
  $('triviaGo').onclick=renderTrivia;
  S.LANES.forEach(function(lane){
    var id=S.results[lane];
    $('claim-'+lane).onclick=function(){ goClaim(byId(id)); };
    if(S.HIDDEN.indexOf(id)>=0) return;
    $('hide-'+lane).onclick=function(){
      apiPost('/api/hide',{id:id})
        .then(function(r){ return r.json(); }).then(function(d){ S.HIDDEN=d.hidden||[]; renderResult(); });
    };
  });
}

/* ---------- trivia 群史认证 ---------- */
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
function loadBoard(){
  fetch('/api/board').then(function(r){ return r.json(); }).then(function(d){
    S.MESSAGES=d.messages||[]; renderBoard();
  }).catch(function(){ $('boardList').innerHTML='<div class="err">留言加载失败，点刷新再试。</div>'; });
}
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
    ?'<div class="msg-text"><input class="reply-input" id="me-'+esc(m.id)+'" maxlength="1000" value="'+esc(m.text)+'">'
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
  // 未知卡 id 的留言降级进闲聊区，绝不让认领墙整墙崩掉（历史脏数据防御）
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
function msgDel(id){ if(confirm('删掉这条留言和它下面的回复？')) boardPost('/api/message/del',{id:id,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig}); }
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
function cmtDel(id){ if(confirm('删掉这条回复？')) boardPost('/api/comment/del',{id:id,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig}); }
/* 成就展示：铭牌（稀有役）→ 牌桌（dz_/mj_）→ 其它。铭牌 id 必须与服务端
   gq/games/mj.py::MJ_PLAQUE_YAKU 的值一致（双倍役满两个 id 共用一条成就）。 */
var NP_ACH=['mj_chinitsu','mj_kokushi','mj_chuuren','mj_chinroto','mj_ryuisou',
  'mj_tsuisou','mj_daisangen','mj_suuankou','mj_tenhou','mj_chiihou'];
function achTileHtml(a,cls){
  return '<div class="ach-tile'+(cls?' '+cls:'')+(a.unlocked?' on':'')+'" title="'+esc(a.desc)+'"><b>'+esc(a.name)+'</b><span>'+esc(a.desc)+'</span></div>';
}
function achSectionHtml(achs,showAll){
  /* showAll=true 个人资料（含未解锁的当目标）；false 群友档案（只回已解锁，空组不画） */
  var all=achs||[];
  var np=all.filter(function(a){ return NP_ACH.indexOf(a.id)>=0; });
  var isTable=function(a){ return /^(dz_|mj_)/.test(a.id)&&NP_ACH.indexOf(a.id)<0; };
  var t=all.filter(isTable), o=all.filter(function(a){ return !isTable(a)&&NP_ACH.indexOf(a.id)<0; });
  if(!showAll){
    var only=function(l){ return l.filter(function(a){ return a.unlocked; }); };
    np=only(np); t=only(t); o=only(o);
  }
  var block=function(label,l,first,cls){
    if(!l.length) return '';
    var head=label+(showAll?'　'+l.filter(function(a){ return a.unlocked; }).length+' / '+l.length:'');
    return '<div class="rc-label" style="margin:'+(first?'0':'16')+'px 0 8px">'+head+'</div>'
      +'<div class="ach-grid">'+l.map(function(a){ return achTileHtml(a,cls); }).join('')+'</div>';
  };
  return block('铭牌 · 稀有役',np,true,'np')+block('牌桌 · 斗地主 / 麻将',t,!np.length)+block('其它成就',o,false);
}
/* 牌桌战绩两行，个人资料与群友档案共用（字段口径：ddz=dz_w 地主胜 / dz_f 农民胜 /
   dz_spring 春天；mj=mj_1..mj_4 各顺位次数，服务端结算时 st_inc 写入） */
function tableStatHtml(st){
  var dzW=st.dz_w||0, dzF=st.dz_f||0, dzS=st.dz_spring||0;
  var m=[st.mj_1||0,st.mj_2||0,st.mj_3||0,st.mj_4||0], mjN=m[0]+m[1]+m[2]+m[3];
  return '<div class="d-item"><b>斗地主</b> '+((dzW+dzF)
      ?('地主胜 '+dzW+' · 农民胜 '+dzF+' · 春天 '+dzS):'还没上过牌桌')+'</div>'
    +'<div class="d-item"><b>璃魂麻将</b> '+(mjN
      ?('头名 '+m[0]+' · 2 位 '+m[1]+' · 3 位 '+m[2]+' · 4 位 '+m[3]+'（共 '+mjN+' 场半庄）'):'还没打过半庄')+'</div>';
}
function showPub(pid){
  apiPost('/api/pass/pub',{pid:pid})
    .then(function(r){ return r.json(); }).then(function(d){
      if(d.error) return;
      var st=d.st||{}, unl=d.ach.filter(function(a){ return a.unlocked; });
      $('pubModal').innerHTML='<div class="tm-card">'
        +'<button class="tm-close" id="pubClose">×</button>'
        +'<div class="rc-label">群友档案</div>'
        +'<div class="tm-title" style="margin:4px 0 2px"><span class="rc-dot"></span>'+esc(d.name)+'</div>'
        +'<div class="tm-sub">积分 '+d.pts+' · 图鉴 '+d.owned+'/'+d.total+(d.quizCard?' · 称号「'+esc(d.quizCard)+'」':'')+'</div>'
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
        +'<div class="d-list" style="margin:10px 0">'
        +'<div class="d-item"><b>五子棋</b> 胜 '+(st.gk_w||0)+' · 负 '+(st.gk_l||0)+' · 平 '+(st.gk_d||0)+'</div>'
        +'<div class="d-item"><b>手速对决</b> 最快 '+(st.duel_best?st.duel_best+' ms':'还没跑过')+'</div>'
        +'<div class="d-item"><b>反应测试</b> 最快 '+(st.rx_best?st.rx_best+' ms':'还没测过')+'</div>'
        +'<div class="d-item"><b>谁是卧底</b> 赢 '+(st.sp_w||0)+' / 玩 '+(st.sp_n||0)+' 局</div>'
        +'<div class="d-item"><b>你画我猜</b> 猜中 '+(st.dw_g||0)+' 次 · 画被猜中 '+(st.dw_p||0)+' 次</div>'
        +'<div class="d-item"><b>数字翻牌记忆</b> 最高 '+(st.chimp_best!=null?st.chimp_best+' 个':'还没玩过')+'</div>'
        +'<div class="d-item"><b>验证码记忆</b> 最高 '+(st.num_best!=null?st.num_best+' 位':'还没玩过')+'</div>'
        +'<div class="d-item"><b>顺序记忆</b> 最高 '+(st.seq_best!=null?st.seq_best+' 步':'还没玩过')+'</div>'
        +'<div class="d-item"><b>扫雷</b> 初 '+(st.mines_best_beg!=null?st.mines_best_beg+'s':'—')+' · 中 '+(st.mines_best_inter!=null?st.mines_best_inter+'s':'—')+' · 高 '+(st.mines_best_exp!=null?st.mines_best_exp+'s':'—')+(st.mines_n?' · 胜率 '+Math.round((st.mines_w||0)*100/st.mines_n)+'%（'+(st.mines_w||0)+'/'+st.mines_n+'）':' 还没排过')+'</div>'
        +tableStatHtml(st)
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
  }
  /* I-06：poolHint 元素已不在标记里（并行批次遗留），判空防炸整条 boot 链 */
  var ph=$('poolHint'); if(ph) ph.textContent=hint;
  $('poolPreview').innerHTML=prev;
}
function loadPools(){
  fetch('/api/gacha/pools').then(function(r){ return r.json(); }).then(function(d){
    S.POOLS=d; setPool(d.default||S.GPOOL);
  }).catch(function(){});
}
function loadOwned(){
  try{ S.owned=JSON.parse(localStorage.getItem('gq-owned')||'{}')||{}; }catch(e){ S.owned={}; }
}
function saveOwned(){ try{ localStorage.setItem('gq-owned',JSON.stringify(S.owned)); }catch(e){} }
function doDraw(n){
  if(!S.PASS){ $('drawResult').innerHTML='<div class="err">通行证还没就绪，刷新一下再抽。</div>'; return; }
  $('drawResult').innerHTML='<div class="empty">卡池转着呢…</div>';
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
    .catch(function(){ $('drawResult').innerHTML='<div class="err">连不上了，稍后再试</div>'; });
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
        if(err){ toast('<span class="err">'+esc(err)+'</span>'); return; }
        S.MY_COSMETICS=d.cosmetics||{};
        toast(isAv?'头像摘下了':'头像换好了 ✓');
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
      ? '<button class="dex-cell got" data-sticker="'+s.id+'" title="No.'+s.id+' · '+s.rarity+' · '+esc(s.label)+'（群里叫「'+esc(s.alias)+'」）"><img src="'+s.file+'" loading="lazy"><span class="dex-rar">'+s.rarity+'</span></button>'
      : '<div class="dex-cell"><span class="dex-no">'+s.id+'</span></div>';
  }).join('');
}
$('draw1').onclick=function(){ doDraw(1); };
$('draw10').onclick=function(){ doDraw(10); };
loadPools();

/* ---------- gomoku ---------- */
var G={room:null,token:null,color:null,name:null,view:null,urlCode:'',pollTimer:null,key:'',chromeKey:'',prevStatus:''};
var RINV={};  // spy/draw/duel 的邀请链接一次性房间号：gInit 读走即清地址栏，boot 后自动进房
var GSIZE=15;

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
function gAction(act,el){
  if(act==='copy') gCopyInvite();
  else if(act==='rematch') gRematch();
  else if(act==='exit') gExit();
  else if(act==='step') gStep();
  else if(act==='take') gTake(el);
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

function renderGomoku(){
  var p=$('gPanel');
  gLoadSession();
  gStopPoll();
  if(!G.room){
    p.innerHTML='<div class="section-title">线上五子棋</div>'
      +'<p class="section-sub">建个房，把房间号甩进群里；对方输号进来就能下。15 路棋盘，五连胜，再来一局自动换先。人在房间满员时进来就是观战位。</p>'
      +'<div class="g-lobby">'
      +'<input id="gName" maxlength="12" placeholder="先起个名（12 字内）">'
      +'<div class="g-form-row"><button class="btn primary" id="gCreate">开新房 →</button></div>'
      +'<div class="g-form-row"><input id="gCode" class="g-code-in" maxlength="4" inputmode="numeric" placeholder="房间号">'
      +'<button class="btn" id="gJoin">进房 →</button></div>'
      +'<div class="composer-status" id="gStatus"></div>'
      +(G.urlCode?'<div class="hint">链接里带了房间号 <b class="mono">'+esc(G.urlCode)+'</b>，填个名就能进。</div>':'')
      +'</div>'
      +'<div class="lb" style="margin-top:20px"><div class="lb-head"><b>五子棋段位榜</b><span>生涯胜场</span></div><div id="gkRows"><div class="empty">加载中…</div></div></div>';
    $('gCreate').onclick=gCreate;
    $('gJoin').onclick=gJoin;
    if(G.urlCode) $('gCode').value=G.urlCode;
    if(S.PASS&&S.PASS.authed&&S.PASS.name&&!$('gName').value) $('gName').value=S.PASS.name;
    loadLeaderboard('gomoku','gkRows',function(x){
      return '<div class="d-item"><b>'+esc(x.name)+'</b>'+x.wins+' 胜 · '+esc(x.tier)+'</div>';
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
function gCreate(){
  var name=$('gName').value.trim();
  if(!name){ gStatus('先起个名',true); return; }
  gPost('/api/gomoku/create',{name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ gStatus(err,true); return; }
    G.room=d.room; G.token=d.token; G.color=d.color;
    gSaveSession(); renderGomoku();
  });
}
function gJoin(){
  var name=$('gName').value.trim(), code=$('gCode').value.trim();
  if(!name){ gStatus('先起个名',true); return; }
  if(!/^\d{4}$/.test(code)){ gStatus('房间号是 4 位数字',true); return; }
  gPost('/api/gomoku/join',{room:code,name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ gStatus(err,true); return; }
    G.name=name;
    G.room=d.room; G.token=d.spectator?d.spec:d.token; G.color=d.spectator?null:d.color;
    gSaveSession(); renderGomoku();
    if(d.spectator) gStatus('座位满了，你现在是观战位，可以发言和接盘');
  });
}
function gBeaconLeave(mode){
  if(G.room&&G.token&&navigator.sendBeacon){
    navigator.sendBeacon('/api/gomoku/leave',
      new Blob([JSON.stringify({room:G.room,token:G.token,mode:mode||'passive'})],{type:'application/json'}));
  }
}
function gExit(){ gBeaconLeave('active'); gClearSession(); renderGomoku(); }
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
  el.innerHTML='<div class="g-roomline"><span class="tag">ROOM</span><b class="g-code mono">'+esc(st.code)+'</b>'
    +'<button class="btn small ghost" data-g="copy">复制邀请</button></div>'
    +'<div class="g-players"><span class="g-p'+(st.turn==='black'&&!over?' act':'')+'">● '+avImg(st.blackAv,st.blackName)+esc(st.blackName||'虚位以待')+'</span>'
    +'<span class="g-vs">VS</span>'
    +'<span class="g-p'+(st.turn==='white'&&!over?' act':'')+'">○ '+avImg(st.whiteAv,st.whiteName)+esc(st.whiteName||'虚位以待')+'</span></div>'
    +'<div class="g-turn'+cls+'">'+esc(txt)+'</div>'+specline+pres;
}
function gRenderActions(){
  var st=G.view, el=$('gActions'); if(!st||!el) return;
  var h='';
  if(st.status==='over'&&G.token) h+='<button class="btn primary" data-g="rematch">再来一局 · 换先 →</button>';
  if(!G.color&&st.takeable){
    if(st.takeable.black) h+='<button class="btn primary" data-g="take" data-seat="black">接盘执黑 →</button>';
    if(st.takeable.white) h+='<button class="btn primary" data-g="take" data-seat="white">接盘执白 →</button>';
  }
  if(G.color) h+='<button class="btn ghost small" data-g="step">退到观战</button>';
  h+='<button class="btn ghost small" data-g="exit">退出房间</button>';
  el.innerHTML=h;
}
function gApply(st){
  if(!st) return;
  G.view=st;
  var boardKey=JSON.stringify([st.board,st.last,st.winline]);
  var specs=st.specs||[];
  var chromeKey=JSON.stringify([st.status,st.turn,st.whiteIn,st.blackName,st.whiteName,st.winner,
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
    if(G.prevStatus&&G.prevStatus!=='over'&&st.status==='over'&&S.PASS) passBoot(); // settle rated points
    G.prevStatus=st.status;
    G.chromeKey=chromeKey; gRenderTop(); gRenderActions();
  }
}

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
function gDraw(){
  var ctx=G.ctx, st=G.view; if(!ctx) return;
  var n=GSIZE, s=G.px, pad=s*0.05, cell=(s-2*pad)/(n-1), r, c, i;
  ctx.clearRect(0,0,s,s);
  ctx.fillStyle='#0F1520'; ctx.fillRect(0,0,s,s);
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
    ctx.beginPath(); ctx.arc(x,y,rad,0,7);
    if(v===1){ ctx.fillStyle='#111826'; ctx.fill(); ctx.lineWidth=1; ctx.strokeStyle='rgba(234,241,248,.45)'; ctx.stroke(); }
    else{ ctx.fillStyle='#E9EFF6'; ctx.fill(); ctx.lineWidth=1; ctx.strokeStyle='rgba(11,15,23,.3)'; ctx.stroke(); }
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
    if(d.ptsGain){ gStatus('这局拿下 +'+d.ptsGain+' 分'); toastPts(d.ptsGain,'五子棋'); }
  });
}

function gStartPoll(){
  gStopPoll();
  G.pollTimer=setInterval(function(){
    if(S.view!=='gomoku'||document.hidden) return;
    gFetchState(true);
  },1500);
}
function gStopPoll(){ if(G.pollTimer){ clearInterval(G.pollTimer); G.pollTimer=null; } }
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
      // spectator tag expired (SPEC_TTL / server restart): silently re-join
      if(G.room&&G.token&&!G.color&&!d.state.you){ gReSpec(); return; }
      gApply(d.state);
    })
    .catch(function(e){
      if(e&&e.gone){ gClearSession(); renderGomoku(); gStatus('上次的房间已经过期了',true); return; }
      if(!quiet) gStatus('连不上了，稍后再试',true);
    });
}
/* ---------- P2 单人游戏：记忆三件 + 扫雷 ---------- */
function soloPost(url,body,cb){
  var p=body||{}; p.pass=S.PASS&&S.PASS.id; p.sig=S.PASS&&S.PASS.sig;
  roomPost(url,p,cb);
}
function livesStr(n){ var s=''; for(var i=0;i<3;i++) s+=(i<n?'●':'<i>○</i>'); return s; }
function soloAbandon(prev){
  // 中途离开：主动让服务端收工结算（没扣完的命也按已过关数给分），一次性
  if(prev==='chimp'&&CH.tok){ soloPost('/api/chimp/end',{token:CH.tok},function(){}); CH.tok=null; }
  if(prev==='num'&&NM.tok){ soloPost('/api/num/end',{token:NM.tok},function(){}); NM.tok=null; }
  if(prev==='seq'){ seqStop(); if(SQ.tok){ soloPost('/api/seq/end',{token:SQ.tok},function(){}); SQ.tok=null; } }
  if(prev==='mines') MN.tok=null;   // 扫雷没通关没踩雷没有结算点，让服务端 TTL 自清
}
function soloLb(board,elId,unit){
  loadLeaderboard(board,elId,function(x){
    return '<div class="d-item"><b>'+esc(x.name)+'</b>'+x.level+' '+unit+' · '+esc(x.tier)+'</div>';
  });
}
function soloOver(stageId,game,label,unit,over,gain){
  var s=$(stageId);
  s.innerHTML='<div class="solo-result"><div class="tag">GAME OVER</div>'
    +'<div style="margin:12px 0">最高 <b>'+over.level+'</b> '+unit+' · '+esc(over.tier||'')+'</div>'
    +'<div class="hint">'+(gain?('+'+gain+' 分已入账（和别的单人游戏共享每天 100 分）'):'这局没拿到分，再来一把')+'</div>'
    +'<div style="margin-top:16px"><button class="btn primary" id="'+game+'Go">再来一局</button></div></div>';
  $(game+'Go').onclick=window[game+'Start'];
}

/* ---- chimp ---- */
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
  setTimeout(chimpClear,1200);
}
function chimpClear(){
  soloPost('/api/chimp/clear',{token:CH.tok,answer:CH.clicks},function(err,d){
    if(err){ CH.busy=false; chimpMsg(err,true); return; }
    if(d.ok){ CH.level=d.level; CH.lives=d.lives; chimpBoard(d.view); chimpMsg('过！下一关 '+d.level+' 个'); }
    else if(d.over){ soloOver('chimpStage','chimp','数字翻牌记忆','个',d,d.gain); }
    else { CH.level=d.level; CH.lives=d.lives; chimpBoard(d.view); chimpMsg('同关再来一题 · 剩 '+d.lives+' 命',true); }
  });
}

/* ---- num ---- */
var NM={tok:null,level:0,lives:3};
function renderNum(){
  $('numPanel').innerHTML='<div class="section-title">验证码记忆</div>'
    +'<p class="section-sub">一串数字亮几秒，藏起来之后原样输回来。答对加一位，答错扣一条命，3 命用完结算。跟收不到的那串短信验证码一个待遇——普通人到 7 位，你肯定不止。</p>'
    +'<div id="numStage"></div>'
    +'<div class="lb"><div class="lb-head"><b>验证码榜</b><span>生涯最高位数</span></div>'
    +'<div id="numRows"><div class="empty">加载中…</div></div></div>';
  numIdle();
  soloLb('num','numRows','位');
}
function numIdle(){
  $('numStage').innerHTML='<div class="solo-result"><button class="btn primary big" id="numGo0">开始 · 从 4 位起 →</button></div>';
  $('numGo0').onclick=numStart;
}
function numStart(){
  soloPost('/api/num/start',{},function(err,d){
    if(err){ numMsg(err,true); return; }
    NM.tok=d.token; NM.level=d.level; NM.lives=d.lives;
    numShow(d.view.digits);
  });
}
function numMsg(msg,isErr){ roomStatus('numStatus',msg,isErr); }
function numShow(digits){
  var ms=1000+700*digits.length;
  $('numStage').innerHTML='<div class="solo-head"><span class="tag">LEVEL '+NM.level+'</span>'
    +'<span class="solo-lives">命 '+livesStr(NM.lives)+'</span></div>'
    +'<div class="solo-big" id="numDigits">'+digits+'</div>'
    +'<div class="solo-bar"><i id="numBar"></i></div>'
    +'<div class="solo-in"><input id="numIn" class="mono" inputmode="numeric" autocomplete="off" hidden>'
    +'<button class="btn primary" id="numGo" hidden>交卷 →</button></div>'
    +'<div class="composer-status" id="numStatus"></div>';
  var bar=$('numBar');
  requestAnimationFrame(function(){ requestAnimationFrame(function(){
    bar.style.transition='width '+ms+'ms linear'; bar.style.width='0%';
  }); });
  setTimeout(function(){
    if(!$('numDigits')) return;   // 人已经切页了，别往空面板里塞
    $('numDigits').textContent='藏好了，凭记忆输回来';
    var inp=$('numIn'); inp.hidden=false; $('numGo').hidden=false; inp.focus();
  },ms);
  $('numGo').onclick=numSubmit;
  $('numIn').onkeydown=function(e){ if(e.key==='Enter') numSubmit(); };
}
function numSubmit(){
  var v=$('numIn').value.trim();
  if(!/^\d+$/.test(v)){ numMsg('只填数字',true); return; }
  $('numGo').disabled=true;
  soloPost('/api/num/clear',{token:NM.tok,answer:v},function(err,d){
    $('numGo').disabled=false;
    if(err){ numMsg(err,true); return; }
    var wait=900;
    if(d.ok){
      NM.level=d.level; NM.lives=d.lives;
      numMsg('对！加到 '+d.level+' 位');
      numFlash('✓ 对！升到 '+d.level+' 位','var(--mint)',wait);
    }
    else if(d.over){ soloOver('numStage','num','验证码记忆','位',d,d.gain); return; }
    else {
      NM.level=d.level; NM.lives=d.lives;
      numMsg('错了，同位数换一串再来 · 剩 '+d.lives+' 命',true);
      numFlash('✗ 错了 · 正确答案 '+esc(d.truth||'?'),'var(--red)',1400);
      wait=1400;
    }
    setTimeout(function(){ if(S.view==='num') numShow(d.view.digits); },wait);
  });
}
function numFlash(msg,color,ms){
  $('numStage').innerHTML='<div class="solo-result"><div class="solo-big" style="color:'+color+'">'+msg+'</div>'
    +'<div class="hint">马上来下一串…</div></div>';
}

/* ---- seq ---- */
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
    else if(d.over){ soloOver('seqStage','seq','顺序记忆','步',d,d.gain); }
    else { SQ.level=d.level; SQ.lives=d.lives; seqShow(d.view.pads); seqMsg('按错了，同关重来 · 剩 '+d.lives+' 命',true); }
  });
}

/* ---- mines ---- */
var MN={tok:null,cols:9,rows:9,n:10,diff:'beg',flag:false,flags:{},left:0,t0:0,timer:null,done:true,opened:[]};
/* 掉线恢复：tok/已开格/旗全部落 localStorage——手机切后台页面被回收后，
   回到扫雷页能接回原局（服务端 SESSIONS TTL 30 分钟内都认这个 token） */
function mnSave(){
  try{ localStorage.setItem('gq-mines-live',JSON.stringify({
    tok:MN.tok,cols:MN.cols,rows:MN.rows,n:MN.n,diff:MN.diff,left:MN.left,
    flags:MN.flags,t0:MN.t0,opened:MN.opened
  })); }catch(e){}
}
function mnClear(){ try{ localStorage.removeItem('gq-mines-live'); }catch(e){} }
/* 格宽 = 可用宽 / 列数，夹在 [下限, 上限] 之间：
   下限保住小屏可点性（不比原来小），上限避免大屏把 9×9 撑成巨块 */
function mnCellPx(cols,diff){
  var st=$('minesStage');
  var avail=st?st.clientWidth:0;
  if(!avail) avail=Math.max(240,Math.min(innerWidth-40,1150));
  var lo=diff==='beg'?32:(diff==='inter'?30:28);
  var base=diff==='beg'?46:(diff==='inter'?38:32);
  // 大屏（高也够）再放大一档，短屏保持不变以免棋盘高过首屏
  var hi=(innerWidth>=1600&&innerHeight>=900)?Math.round(base*1.18):base;
  var calc=Math.floor((avail-(cols-1)*2)/cols);
  return Math.max(lo,Math.min(hi,calc));
}
function mnFit(){
  var g=$('mnGrid'); if(!g) return;
  var px=mnCellPx(MN.cols,MN.diff);
  g.style.setProperty('--mncell',px+'px');
  g.style.gridTemplateColumns='repeat('+MN.cols+','+px+'px)';
  g.style.setProperty('--mnfs',Math.max(14,Math.min(20,Math.round(px*0.42)))+'px');
}
/* I-01b：手机端地址栏收展只变高度，别跟着重算引起回流跳动——resize 只认宽度变化 */
var _mnLastW=0;
window.addEventListener('resize',function(){
  if(innerWidth!==_mnLastW){ _mnLastW=innerWidth; mnFit(); }
});
function renderMines(){
  $('minesPanel').innerHTML='<div class="section-title">扫雷</div>'
    +'<p class="section-sub">经典规则：数字 = 周围 8 格的雷数，把所有没雷的格子翻开就赢。雷图和计时都在服务器上，首击必安全。长按（或先点「插旗模式」）标雷。</p>'
    +'<div class="solo-diff" id="mnDiff">'
    +'<button class="btn" data-d="beg">初级 9×9 · 10 雷</button>'
    +'<button class="btn" data-d="inter">中级 16×16 · 40 雷</button>'
    +'<button class="btn" data-d="exp">高级 30×16 · 99 雷</button>'
    +'</div>'
    +'<div id="minesStage"></div>'
    +'<div class="lb"><div class="lb-head"><b>初级榜</b><span>9×9 · 10 雷最快通关</span></div>'
    +'<div id="minesRowsBeg"><div class="empty">加载中…</div></div></div>'
    +'<div class="lb"><div class="lb-head"><b>中级榜</b><span>16×16 · 40 雷最快通关</span></div>'
    +'<div id="minesRowsInter"><div class="empty">加载中…</div></div></div>'
    +'<div class="lb"><div class="lb-head"><b>高级榜</b><span>30×16 · 99 雷最快通关</span></div>'
    +'<div id="minesRowsExp"><div class="empty">加载中…</div></div></div>';
  $('mnDiff').onclick=function(e){
    var b=e.target.closest('[data-d]');
    if(b) minesNew(b.getAttribute('data-d'));
  };
  minesNew('beg');
  minesRestore();
  minesLb();
}
/* 掉线/页面被回收后接回原局：本地存的已开格+旗重绘，token 服务端 30 分钟内仍认 */
function minesRestore(){
  var live=null;
  try{ live=JSON.parse(localStorage.getItem('gq-mines-live')||'null'); }catch(e){}
  if(!live||!live.tok||!live.opened||!live.opened.length) return;
  MN.tok=live.tok; MN.cols=live.cols; MN.rows=live.rows; MN.n=live.n; MN.diff=live.diff;
  MN.left=live.left; MN.flags=live.flags||{}; MN.t0=live.t0||0;
  MN.opened=live.opened; MN.done=false; MN.flag=false;
  mnBuildStage();
  MN.opened.forEach(function(c){
    var el2=mnCell(c.x,c.y,'open',c.n>0?c.n:'');
    if(c.n>0) el2.classList.add('n'+c.n);
  });
  Object.keys(MN.flags).forEach(function(k){
    var p=k.split(',');
    var el2=$('mnGrid').children[(+p[1])*MN.cols+(+p[0])];
    if(el2&&!el2.classList.contains('open')) el2.classList.add('flag');
  });
  minesMsg('已接回上一局（服务端 30 分钟内的局都认）');
}
function minesLb(){
  [["beg","minesRowsBeg"],["inter","minesRowsInter"],["exp","minesRowsExp"]].forEach(function(p){
    loadLeaderboard('mines&diff='+p[0],p[1],function(x){
      return '<div class="d-item"><b>'+esc(x.name)+'</b>'+x.secs+'s · 胜率 '
        +(x.rate!=null?x.rate+'%（'+x.w+'/'+x.n+'）':'—')+' · '+esc(x.tier)+'</div>';
    });
  });
}
function minesMsg(msg,isErr){ roomStatus('minesStatus',msg,isErr); }
function minesNew(diff){
  MN.diff=diff; MN.done=true; MN.flag=false; MN.opened=[];
  if(MN.timer){ clearInterval(MN.timer); MN.timer=null; }
  soloPost('/api/mines/new',{diff:diff},function(err,d){
    if(err){ minesMsg(err,true); return; }
    MN.tok=d.token; MN.cols=d.cols; MN.rows=d.rows; MN.n=d.mines;
    MN.flags={}; MN.done=false; MN.t0=0; MN.left=d.mines;
    mnBuildStage();
    mnSave();
  });
}
/* 棋盘 DOM 构建与事件绑定：开新局和断线恢复共用，全部以 MN 当前状态为准 */
function mnBuildStage(){
  var cellPx=mnCellPx(MN.cols,MN.diff)+'px';
  var g='<div class="solo-head"><span class="tag">'+DIFF_CN[MN.diff]+' · 剩 <span id="mnLeft">'+MN.left+'</span> 雷 · <span id="mnClock">0.0s</span></span>'
    +'<button class="btn small" id="mnFlag">'+(MN.flag?'插旗中（点击还原）':'插旗模式')+'</button></div>'
    +'<div class="mn-grid" id="mnGrid" style="--mncell:'+cellPx+';grid-template-columns:repeat('+MN.cols+','+cellPx+')">';
  for(var y=0;y<MN.rows;y++) for(var x=0;x<MN.cols;x++)
    g+='<button class="mn-cell" data-x="'+x+'" data-y="'+y+'"></button>';
  g+='</div><div class="composer-status" id="minesStatus"></div>';
  $('minesStage').innerHTML=g;
  mnFit();
  $('mnFlag').onclick=function(){ MN.flag=!MN.flag; this.textContent=MN.flag?'插旗中（点击还原）':'插旗模式'; };
  $('mnGrid').onclick=function(e){
    var el=e.target.closest('.mn-cell');
    if(el&&!MN.done) mnTap(el,false);
  };
  $('mnGrid').oncontextmenu=function(e){
    var el=e.target.closest('.mn-cell');
    if(el&&!MN.done){
      e.preventDefault();
      // I-01d：触屏长按已由下面的计时器处理过，contextmenu 别再 toggle 一次（会互相抵消）
      if(MN.lpAt&&Date.now()-MN.lpAt<1000&&el===MN.lpEl) return;
      mnTap(el,true);
    }
  };
  // I-01d：iOS Safari 长按插旗——500ms 计时器兜底，不依赖 contextmenu
  var lpTimer=null;
  $('mnGrid').addEventListener('touchstart',function(e){
    var el=e.target.closest('.mn-cell');
    if(!el||MN.done) return;
    lpTimer=setTimeout(function(){
      lpTimer=null; MN.lpAt=Date.now(); MN.lpEl=el;
      mnTap(el,true);
    },500);
  },{passive:true});
  $('mnGrid').addEventListener('touchend',function(e){
    // 长按刚插完旗：拦掉合成 click，防止把刚标的旗又翻开
    if(MN.lpAt&&Date.now()-MN.lpAt<800){ if(e.cancelable) e.preventDefault(); }
    if(lpTimer){ clearTimeout(lpTimer); lpTimer=null; }
  });
  $('mnGrid').addEventListener('touchmove',function(){ if(lpTimer){ clearTimeout(lpTimer); lpTimer=null; } },{passive:true});
  $('mnGrid').addEventListener('touchcancel',function(){ if(lpTimer){ clearTimeout(lpTimer); lpTimer=null; } });
  if(MN.t0&&!MN.timer){
    // 恢复局：计时从首击时刻续跑
    MN.timer=setInterval(function(){
      var el2=$('mnClock'); if(el2) el2.textContent=((Date.now()-MN.t0)/1000).toFixed(1)+'s';
    },200);
  }
}
var DIFF_CN={beg:'初级',inter:'中级',exp:'高级'};
function mnClickReq(x,y,attempt,cb){
  // 弱网一次抖动不该废掉一局：网络类失败自动重试一次，其余错误原样上抛
  soloPost('/api/mines/click',{token:MN.tok,x:x,y:y},function(err,d){
    if(err&&/连不上/.test(err)&&attempt<1){
      minesMsg('网络抖了一下，自动重试中…');
      setTimeout(function(){ mnClickReq(x,y,attempt+1,cb); },700);
      return;
    }
    cb(err,d);
  });
}
function mnTap(el,flagToggle){
  if(MN.done) return;
  var x=+el.getAttribute('data-x'), y=+el.getAttribute('data-y');
  if(flagToggle||MN.flag){
    if(el.classList.contains('open')) return;
    el.classList.toggle('flag');
    if(el.classList.contains('flag')) MN.flags[x+','+y]=1; else delete MN.flags[x+','+y];
    $('mnLeft').textContent=MN.n-Object.keys(MN.flags).length;
    mnSave();
    return;
  }
  if(el.classList.contains('flag')||el.classList.contains('open')) return;
  if(!MN.t0) MN.t0=Date.now();
  if(!MN.timer) MN.timer=setInterval(function(){
    var el2=$('mnClock'); if(el2) el2.textContent=((Date.now()-MN.t0)/1000).toFixed(1)+'s';
  },200);
  mnClickReq(x,y,0,function(err,d){
    if(err){
      if(MN.tok===null) return;
      if(/已经过期/.test(err)){ mnClear(); minesMsg('上一局已过期，开新一局',true); setTimeout(function(){ minesNew(MN.diff); },600); return; }
      minesMsg(err,true); return;
    }
    if(d.mine){
      MN.done=true; mnClear(); clearInterval(MN.timer);
      d.mines.forEach(function(m){ mnCell(m.x,m.y,'boom','✱'); });
      mnCell(x,y,'boom','✱');
      minesMsg('踩雷了 · 辛苦费 +'+d.gain+' 分',true);
      var s=$('minesStage');
      var box=document.createElement('div');
      box.className='solo-result';
      box.innerHTML='<button class="btn primary" id="mnAgain">再来一局</button>';
      s.appendChild(box);
      box.scrollIntoView({behavior:'smooth',block:'nearest'});  /* I-01c：结算别藏在棋盘下面等人滑 */
      $('mnAgain').onclick=function(){ minesNew(MN.diff); };
      return;
    }
    (d.cells||[]).forEach(function(c){
      MN.opened.push(c);
      var el2=mnCell(c.x,c.y,'open',c.n>0?c.n:'');
      if(c.n>0) el2.classList.add('n'+c.n);
    });
    mnSave();
    if(d.over&&d.win){
      MN.done=true; mnClear(); clearInterval(MN.timer);
      minesMsg('通关！'+d.secs+'s · +'+d.gain+' 分'+((d.best==null||d.secs<d.best)?'（新纪录）':''));
      var s2=$('minesStage');
      var box2=document.createElement('div');
      box2.className='solo-result';
      box2.innerHTML='<div class="tag">'+DIFF_CN[MN.diff]+' CLEAR</div><div style="margin:10px 0">'+d.secs+'s · '+esc(d.tier||'')+'</div>'
        +'<div class="hint">+'+d.gain+' 分（单人游戏共享每天 100 分）</div>'
        +'<div style="margin-top:14px"><button class="btn primary" id="mnAgain">再来一局</button></div>';
      s2.appendChild(box2);
      box2.scrollIntoView({behavior:'smooth',block:'nearest'});  /* I-01c：通关提示滚进视野，别停在棋盘下面 */
      $('mnAgain').onclick=function(){ minesNew(MN.diff); };
      if(d.pts!=null) ptsSet(d.pts);
      minesLb();
    }
  });
}
function mnCell(x,y,cls,text){
  var el=$('mnGrid').children[y*MN.cols+x];
  if(!el) return el;
  el.classList.add(cls);
  if(!el.classList.contains('open')) el.classList.add('open');
  if(cls==='flag') el.classList.add('flag');
  if(text!==undefined) el.textContent=text;
  return el;
}

/* ---- hongbao（官方红包）---- */
var HB={info:null,grabbed:{},lastId:'',alerted:'',alertTimer:null};
try{ HB.grabbed=JSON.parse(localStorage.getItem('gq-hb-grabbed')||'{}')||{}; }catch(e){}
function hbSaveGrabbed(){ try{ localStorage.setItem('gq-hb-grabbed',JSON.stringify(HB.grabbed)); }catch(e){} }
/* 房间状态文案改由服务端 alive/ended/wait 驱动，见 renderRooms */
var HB_GAME={gomoku:'五子棋',spy:'谁是卧底',draw:'你画我猜',duel:'手速对决',ddz:'斗地主',mj:'璃魂麻将',hb:'官方红包'};
function hbLoop(){
  var q=(S.PASS&&S.PASS.id)?('?pass='+encodeURIComponent(S.PASS.id)+'&sig='+encodeURIComponent(S.PASS.sig)):'';
  fetch('/api/state'+q).then(function(r){ return r.json(); }).then(function(d){
    if(d.hb) hbApply(d.hb);
  }).catch(function(){});
  fetch('/api/rooms').then(function(r){ return r.json(); }).then(function(d){
    S.ROOMS=d.rooms||[]; if(S.view==='home') renderRooms();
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
  $('hbAlertAmt').textContent=act.total+' 分';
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
        f.innerHTML='已抢<br>'+mine+' 分';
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
      if(HB.alerted&&HB.grabbed[HB.alerted]==null) toast('这轮红包结束了 · 没抢到就等下一包');
      HB.alerted='';
    }
    var card=document.querySelector('.module[data-go="hb"]');
    if(card) card.classList.toggle('hb-live',!!info.active);
  }
  if(S.view==='hb') renderHb();
}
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
  if(S.view==='hb'){
    var el=$('hbCount');
    if(el&&act) el.textContent=s+'s';
  }
}
setInterval(hbTick,500);
function hbGrabDirect(){
  // 任意视图一键抢：单人游戏玩到一半点悬浮球/播报条，绝不跳页打断
  if(!HB.info||!HB.info.active) return;
  if(!S.PASS||!S.PASS.id){ toast('登录通行证才能抢红包'); return; }
  if(HB.grabbed[HB.info.active.id]!=null){ toast('这轮已经抢过了 · +'+HB.grabbed[HB.info.active.id]+' 分'); return; }
  roomPost('/api/hb/grab',{pass:S.PASS.id,sig:S.PASS.sig},function(err,d){
    if(err){ toast(err); return; }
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
    +'<p class="section-sub">在线满 3 人，随机时间开一局：'+(act?('现在就有一包在桌上！'):'满 3 人在线后随机 8-20 分钟开一包，20-30 分拆 3-5 份拼手气。每日全站额度 240 分，发完即止。')+'</p>'
    +'<div class="hb-stage">';
  if(act){
    var mine=HB.grabbed[act.id];
    html+='<div class="hb-big'+(mine!=null?'':' on')+'">'
      +(mine!=null
        ?('<b>+'+mine+' 分</b><span>这个红包你已经抢过了</span>')
        :('<b>'+act.total+' 分</b><span>拆 '+act.nPieces+' 份 · 剩 '+act.left+' 份 · <span id="hbCount">--s</span></span>'))
      +'</div>';
    if(mine==null) html+='<button class="btn primary big" id="hbGo">拼手气，抢 →</button>';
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
    var avs=r.avs||[];
    var names=(r.names||[]).map(function(x,i){ return avImg(avs[i],x)+esc(x); }).join('、');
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
    var b=e.target.closest('[data-room-go]');
    if(!b) return;
    var code=b.getAttribute('data-room-go'), game=b.getAttribute('data-room-game');
    if(game==='hb'){ showView('hb'); return; }
    if(game==='gomoku'){ showView('gomoku'); gAutoJoin(code); return; }
    showView(game); roomAutoJoin(game, code);
  };
  box.onkeydown=function(e){
    if(e.key!=='Enter'&&e.key!==' ') return;
    if(e.target&&e.target.tagName==='BUTTON') return;
    var row=e.target&&e.target.closest?e.target.closest('[data-room-go]'):null;
    if(row){ e.preventDefault(); row.click(); }
  };
}

function gInit(){
  var m=location.search.match(/[?&]gomoku=(\d{4})/);
  G.urlCode=m?m[1]:'';
  RINV={};
  ['spy','draw','duel','ddz','mj'].forEach(function(g){
    var mm=location.search.match(new RegExp('[?&]'+g+'=(\\d{4})'));
    if(mm) RINV[g]=mm[1];
  });
  if(G.urlCode||Object.keys(RINV).length){
    // 邀请链接一次性：房间号读走就清出地址栏，刷新不再自动进房（gomoku+spy+draw+duel+ddz+mj 统一）
    try{ var q=location.search.slice(1).split('&').filter(function(x){ return x && !/^(gomoku|spy|draw|duel|ddz|mj)=/.test(x); });
      history.replaceState(null,'',location.pathname+(q.length?'?'+q.join('&'):'')); }catch(e){}
  }
  window.addEventListener('pagehide',function(){ gBeaconLeave('passive'); });
  window.addEventListener('resize',function(){
    if(S.view==='gomoku'&&G.view) gSetupCanvas();
  });
}

/* ---------- rooms: spy / draw / duel ---------- */
function roomPost(url,body,cb){
  apiPost(url,body)
    .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
    .then(function(res){ cb(res.ok?null:(res.d.error||'出了点问题'), res.d); })
    .catch(function(){ cb('连不上了，稍后再试'); });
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
    +'<input id="'+o.pfx+'Name" maxlength="12" placeholder="先起个名（12 字内）">'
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
function roomPlayersHtml(list,cls){
  return '<div class="rchips">'+list.map(function(p){
    return '<span class="rchip '+cls(p)+'">'+(p.here?'':'<i></i>')+avImg(p.av,p.name)+esc(p.name)+'</span>';
  }).join('')+'</div>';
}
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  var rc=e.target.closest('[data-rcopy]');
  if(rc){ copyInvite(rc.getAttribute('data-rcode'),rc.getAttribute('data-rcopy')); }
});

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
  if(st.status==='over'&&S.PASS&&!SPY.booted){ SPY.booted=true; toastPts(st.myGain,'卧底结算'); passBoot(); }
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
      return '<span class="rchip '+c+'">'+avImg(x.av,x.name)+esc(x.name)+mark+'</span>';
    }).join('');
  if(!playing){
    if(over){
      html+='<div class="wcard"><b>'+(st.winner==='spy'?'卧底获胜':(st.winner==='civilian'?'平民获胜':'人数不足，本局解散（不计积分）'))+'</b>'
        +'<span class="wrole">'+st.players.map(function(x){ return esc(x.name)+(x.role==='spy'?'（卧底）':'（平民）'); }).join(' · ')+'</span></div>';
      if(st.host) html+='<div class="g-actions" style="justify-content:flex-start;margin-bottom:14px"><button class="btn primary" data-sact="again">再来一局（重新发词）→</button></div>';
    } else {
      html+='<div class="hint" style="margin-bottom:14px">等房主发词。人数到 3 就能开。</div>';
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
        +(cd?('⏱ '+cd+'s 后没交的标「未提交」并直接开投。'):'')+'</div>';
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
        html+='<div class="rchips">'+st.players.filter(function(x){ return x.alive&&!x.mine; }).map(function(x){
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
  p.innerHTML=html;
  if(keepText!==null&&$('spyText')) $('spyText').value=keepText;
}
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
      sub:'3-8 人。每人领一个词，只有卧底的词不一样：一句话描述它，然后投票揪人。平民揪对卧底获胜，卧底活到最后获胜。',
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

/* ---------- duel ---------- */
var DUL={room:null,token:null,view:null,poll:null,key:'',goTimer:null};
function dulStopPoll(){ if(DUL.poll){ clearInterval(DUL.poll); DUL.poll=null; } dulClearTimer(); }
function dulClearTimer(){ if(DUL.goTimer){ clearTimeout(DUL.goTimer); DUL.goTimer=null; } }
function dulSave(){ try{ localStorage.setItem('gq-duel',JSON.stringify({room:DUL.room,token:DUL.token})); }catch(e){} }
function dulLoad(){ var s=null; try{ s=JSON.parse(localStorage.getItem('gq-duel')||'null'); }catch(e){} DUL.room=(s&&s.room)||null; DUL.token=(s&&s.token)||null; }
function dulPollFast(){ if(DUL.poll){ clearInterval(DUL.poll); } DUL.poll=setInterval(function(){ if(S.view!=='duel'||document.hidden) return; dulFetch(true); },600); }
function dulPollSlow(){ if(DUL.poll){ clearInterval(DUL.poll); } DUL.poll=setInterval(function(){ if(S.view!=='duel'||document.hidden) return; dulFetch(true); },2000); }
function dulFetch(quiet){
  roomPollSafe('/api/duel/state?room='+encodeURIComponent(DUL.room)+'&token='+encodeURIComponent(DUL.token||''),function(d,gone){
    if(gone){ DUL.room=null;DUL.token=null;dulSave();renderDuel();roomStatus('duelStatus','上次的房间已经过期了',true); return; }
    if(d) dulApply(d.state);
  },quiet);
}
function dulApply(st){
  DUL.view=st;
  var roundKey=st.round+':'+(st.goAt||'');
  if(roundKey!==DUL.roundKey){
    DUL.roundKey=roundKey;
    DUL.clicked=false; DUL.green=false;
    dulClearTimer();
    if(st.status==='armed'&&st.goAt){
      var wait=Math.max(0,st.goAt-st.serverNow);
      DUL.goTimer=setTimeout(function(){ DUL.green=true; dulRender(); },wait);
    }
  }
  var key=JSON.stringify([st.status,st.round,st.results,st.players.map(function(p){ return p.here?'1':'0'; }).join(''),st.you&&st.you.clicked]);
  var speed=(st.status==='armed')?'fast':'slow';
  if(DUL.speed!==speed){ DUL.speed=speed; (speed==='fast'?dulPollFast:dulPollSlow)(); }
  if(key===DUL.key) return;
  DUL.key=key;
  dulRender();
  if(st.status==='results'&&S.PASS&&!DUL.booted){ DUL.booted=true; toastPts(st.myGain,'手速对决'); passBoot(); }
  if(st.status!=='results') DUL.booted=false;
}
function dulRender(){
  var st=DUL.view, host=$('duelGame');
  if(!st||!host) return;
  var html=roomTopHtml('duel',st)
    +roomPlayersHtml(st.players,function(){ return ''; });
  if(st.status==='lobby'){
    html+='<div class="hint" style="margin:14px 0">人到齐后，任何人点下面这块板：板子会随机在 1.5~4 秒内变绿，变绿瞬间抢点，服务端按到达顺序排名。前 10 轮/天记积分。</div>'
      +'<div class="duel-panel is-idle" id="dulPanel"><div class="r-kicker">ready</div><div class="r-big">—</div><div class="r-tip">点这里开一轮</div></div>';
  } else if(st.status==='armed'){
    var cls=DUL.clicked?'is-done':(DUL.green?'is-go':'is-wait');
    var big=DUL.clicked?'已出手':(DUL.green?'抢！':'···');
    var tip=DUL.clicked?'等其他人交卷':(DUL.green?'就是现在':'屏住呼吸，变绿再点');
    html+='<div class="duel-panel '+cls+'" id="dulPanel"><div class="r-kicker">round '+st.round+'</div><div class="r-big">'+big+'</div><div class="r-tip">'+tip+'</div></div>';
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
      if(st.status==='armed'){ DUL.clicked=true; dulRender(); roomPost('/api/duel/click',{room:DUL.room,token:DUL.token,round:st.round},function(err,d){ if(err){ DUL.clicked=false; roomStatus('duelStatus',err,true); } else dulApply(d.state); }); }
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
      sub:'2-8 人同一间房。板子随机变绿，变绿那瞬间抢点，服务端按到达顺序排名：第一名 +10，依次递减。每天前 10 轮记积分。',
      urlCode:q})
      +'<div class="lb" style="margin-top:20px"><div class="lb-head"><b>手速榜</b><span>生涯最快</span></div><div id="duelRows"><div class="empty">加载中…</div></div></div>';
    $('duelCreate').onclick=dulCreate; $('duelJoin').onclick=dulJoin;
    if(q) $('duelCode').value=q;
    if(presetName()) $('duelName').value=presetName();
    loadLeaderboard('duel','duelRows',function(x){
      return '<div class="d-item"><b>'+esc(x.name)+'</b>'+x.ms+' ms · '+esc(x.tier)+'</div>';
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
  var key=JSON.stringify([st.status,st.phase,st.round,st.players,st.painterName,st.feed.length,st.word,st.correctName,st.log.length,st.you&&st.you.done]);
  if(key!==DRW.key){
    DRW.key=key;
    drwRenderShell();
  }
  drwUpdateTimer();
  if(st.phase==='reveal'&&S.PASS&&!DRW.booted){ DRW.booted=true; toastPts(st.myGain,'你画我猜'); passBoot(); }
  if(st.phase!=='reveal') DRW.booted=false;
}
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
  var html=roomTopHtml('draw',st)
    +'<div class="g-turn" id="dTurn"></div>'
    +roomPlayersHtml(st.players,function(x){ return ''; });
  if(st.status!=='playing'){
    if(st.host&&st.status==='lobby') html+='<div class="g-actions" style="justify-content:flex-start;margin:14px 0"><button class="btn primary" data-dract="start">开局 →</button></div>';
    if(st.host&&st.status==='lobby'&&st.players.length<2) html+='<div class="hint" style="margin-bottom:14px">至少 2 人（1 画 1 猜）。</div>';
    if(st.phase==='reveal'||st.status==='over') html+='<div class="wcard"><b>词是「'+esc(st.word||'?')+'」</b><span class="wrole">'+esc(st.correctName?('被 '+st.correctName+' 猜中'):'没人猜中')+'</span></div>'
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
    if(reveal) html+='<div class="g-actions" style="justify-content:flex-start;margin-bottom:14px"><button class="btn primary" data-dract="next">下一轮 →</button></div>';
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
        card.innerHTML='<b>'+(roundTag?roundTag+' · ':'')+'你猜我画</b><span class="wrole">'+(st.wordLen?('这个词共 <b>'+st.wordLen+'</b> 个字 · '):'')+(iDone?'你已猜对（局内 +'+(st.hitCount<=3?[8,6,4][st.hitCount-1]:4)+'），等其他群友或等计时':'答案在下面输入，抢第一个（局内 +8）')+'</span>';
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
      return '<div class="d-item"><b>'+esc(x.name)+'</b>猜中 '+x.guesses+' 次 · '+esc(x.tier)+'</div>';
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

/* ---------- ddz 斗地主（牌型/流程全在服务端，前端只管选牌和贴状态） ---------- */
var DDZ={room:null,token:null,view:null,poll:null,key:'',sel:[]};
var DDZ_RN=['3','4','5','6','7','8','9','10','J','Q','K','A','2'];
var DDZ_ST=['♠','♥','♣','♦'];
var DDZ_TYPE={single:'单张',pair:'对子',triple:'三张',triple1:'三带一',triple2:'三带对',
  straight:'顺子',pairseq:'连对',plane:'飞机',plane1:'飞机带小翼',plane2:'飞机带大翼',
  four2:'四带二',four2p:'四带两对',bomb:'炸弹',rocket:'王炸'};
function ddzStopPoll(){ if(DDZ.poll){ clearInterval(DDZ.poll); DDZ.poll=null; } }
function ddzSave(){ try{ localStorage.setItem('gq-ddz',JSON.stringify({room:DDZ.room,token:DDZ.token})); }catch(e){} }
function ddzLoad(){ var s=null; try{ s=JSON.parse(localStorage.getItem('gq-ddz')||'null'); }catch(e){} DDZ.room=(s&&s.room)||null; DDZ.token=(s&&s.token)||null; }
function ddzCardMeta(c){
  if(c===52||c===53) return {joker:true,big:c===53};
  var su=c%4; return {r:DDZ_RN[Math.floor(c/4)], s:DDZ_ST[su], red:(su===1||su===3)};
}
function ddzCardHtml(c,small,sel){
  var m=ddzCardMeta(c), cls='pcard'+(small?' sm':'')+(m.red||m.big?' red':'')+(sel?' sel':'');
  var rank=m.joker?'王':m.r, suit=m.joker?(m.big?'大':'小'):m.s;
  return '<span class="'+cls+'" data-card="'+c+'"><b>'+rank+'</b><i>'+suit+'</i></span>';
}
function ddzFetch(){
  roomPollSafe('/api/ddz/state?room='+encodeURIComponent(DDZ.room)+'&token='+encodeURIComponent(DDZ.token||''),function(d,gone){
    if(gone){ DDZ.room=null;DDZ.token=null;ddzSave();awayClear('ddz');renderDdz();roomStatus('ddzStatus','上次的房间已经过期了',true); return; }
    if(d) ddzApply(d.state);
  });
}
function ddzStartPoll(){
  ddzStopPoll();
  DDZ.poll=setInterval(function(){
    if(S.view!=='ddz'||document.hidden) return;
    ddzFetch();
  },1000);
}
function ddzApply(st){
  DDZ.view=st;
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
    return '<span class="rchip'+(p.left?' dead':(p.here?'':' off'))+'">'
      +(p.here?'':'<i></i>')+avImg(p.av,p.name)+esc(p.name)+(bits.length?'<b style="font-weight:600">· '+bits.join(' · ')+'</b>':'')+'</span>';
  }).join('');
}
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
function ddzRender(){
  var st=DDZ.view, p=$('ddzPanel');
  if(!st||!p) return;
  var host=$('ddzGame');
  // 首帧就把「轮到谁」拼进 HTML。原实现在 host.innerHTML 赋值之前写
  // $('dTurn').innerHTML，刷新 / 中途进房时节点尚不存在 → TypeError → 整桌空白。
  var inGame=(st.status==='playing'&&st.phase!=='over');
  var bidding=inGame&&st.phase==='bidding';
  var myTurn=inGame&&!!(st.you&&st.you.isTurn);
  var secs=inGame?ddzTimerSec(st, bidding?st.bidEndsAt:st.turnEndsAt):null;
  var turnTxt=inGame
    ?('<b>'+esc(bidding?(st.bidTurnName||''):(st.turnName||''))+'</b> '+(bidding?'叫分中':'出牌中')
       +(secs!=null?(' · '+secs+'s'):''))
    :'';
  var html=roomTopHtml('ddz',st)
    +(inGame?'<div class="tbl"><div class="tbl-turn">'+turnTxt+'</div>':'')
    +'<div class="'+(inGame?'tbl-seats':'ddz-seatline')+'">'+ddzSeatChips(st)+'</div>';
  if(st.status!=='playing'){
    if(st.host&&st.status==='lobby'){
      html+='<div class="g-actions" style="justify-content:flex-start;margin:14px 0"><button class="btn primary" data-ddact="start">开局 →</button></div>';
      if(st.players.length<3) html+='<div class="hint" style="margin-bottom:14px">斗地主要 3 个人，还差 '+(3-st.players.length)+' 位。甩房号给群友。</div>';
    } else if(st.status==='lobby'){
      html+='<div class="hint" style="margin-bottom:14px">等房主开局（3 人齐了就能开）。</div>';
    }
    html+='<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-ddact="exit">退出房间</button></div>';
    host.innerHTML=html; ddzBindShell(); ddzFit(); return;
  }
  if(st.phase==='over'){
    var sgs=st.standings||[];
    html+='<div class="solo-result" style="text-align:left"><div class="tag">GAME OVER · '+(st.spring?'春天！':'')+st.mult+' 倍</div>'
      +sgs.map(function(s){ return '<div class="d-item"><b>'+esc(s.name)+(s.role==='地主'?' 👑':'')+'</b>'
        +(s.win?'胜':'负')+' · 局内 '+s.score+' 分</div>'; }).join('')
      +(st.host?'<div class="g-actions" style="margin-top:14px;justify-content:flex-start"><button class="btn primary" data-ddact="start">再来一局 →</button></div>'
               :'<div class="hint" style="margin-top:10px;display:block">等房主开下一局</div>')
      +'</div>';
    html+='<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-ddact="exit">退出房间</button></div>';
    host.innerHTML=html; ddzBindShell(); ddzFit(); return;
  }
  if(st.landlordName){
    html+='<div class="tbl-meta" style="margin:2px 0 10px"><span>地主 <b>'+esc(st.landlordName)+'</b></span>'
      +'<span>底牌</span>'+(st.bottom||[]).map(function(c){ return ddzCardHtml(c,true); }).join('')
      +'<span>×'+st.mult+' 倍'+(st.bombCount?(' · '+st.bombCount+' 炸'):'')+'</span></div>';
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
      html+='<div class="tbl-actions">'
        +'<button class="btn" data-ddbid="0">不叫</button>'
        +[1,2,3].map(function(n){ return '<button class="btn'+(n===3?' primary':'')+'" data-ddbid="'+n+'"'
          +((best>0&&n<=best)?' disabled':'')+'>'+n+' 分</button>'; }).join('')+'</div>';
    } else {
      html+='<div class="tbl-hint">等其他人叫分（15 秒不叫自动过）。</div>';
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
      html+='<div class="tbl-actions">'
        +'<button class="btn primary" data-ddact="play"'+(DDZ.sel.length?'':' disabled')+'>出牌（'+DDZ.sel.length+' 张）</button>'
        +(last?'<button class="btn" data-ddact="pass">不出</button>':'')
        +(DDZ.sel.length?'<button class="btn ghost small" data-ddact="clearsel">重选</button>':'')
        +'</div>';
    } else {
      html+='<div class="tbl-hint">等 <b>'+esc(st.turnName||'')+'</b> 出牌。掉线超时有规则代打，不用干等。</div>';
    }
  }
  html+=(inGame?'</div>':'')
    +'<div class="g-actions" style="justify-content:flex-start;align-items:center;gap:12px">'
    +'<button class="btn ghost small" data-ddact="exit">暂离牌桌</button>'
    +'<span class="hint" style="font-size:12px">座位和手牌留着，回来接着打</span></div>';
  host.innerHTML=html;
  ddzBindShell(); ddzFit();
}
function ddzBindShell(){
  Array.prototype.forEach.call(document.querySelectorAll('[data-ddact]'),function(b){
    var act=b.getAttribute('data-ddact');
    b.onclick=function(){
      if(act==='start'){ roomPost('/api/ddz/start',{room:DDZ.room,token:DDZ.token},function(err,d){ if(err) roomStatus('ddzStatus',err,true); else if(d.state) ddzApply(d.state); }); }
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
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  var card=e.target.closest('.pcards:not(.pcards-ro) [data-card]');
  if(!card) return;
  var c=parseInt(card.getAttribute('data-card'),10);
  var i=DDZ.sel.indexOf(c);
  if(i>=0) DDZ.sel.splice(i,1); else DDZ.sel.push(c);
  card.classList.toggle('sel',i<0);
  var btn=document.querySelector('[data-ddact="play"]');
  if(btn) btn.textContent='出牌（'+DDZ.sel.length+' 张）';
});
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
  p.innerHTML='<div id="ddzGame"></div><div class="composer-status" id="ddzStatus"></div>';
  ddzFetch();
  ddzStartPoll();
}
/* ---------- mj 璃魂麻将（役种/点数在服务端走库，前端只管贴牌面和发行动） ---------- */
var MJ={room:null,token:null,view:null,poll:null,key:'',sel:null};
var MJ_FILE=['Man1','Man2','Man3','Man4','Man5','Man6','Man7','Man8','Man9',
  'Pin1','Pin2','Pin3','Pin4','Pin5','Pin6','Pin7','Pin8','Pin9',
  'Sou1','Sou2','Sou3','Sou4','Sou5','Sou6','Sou7','Sou8','Sou9',
  'Ton','Nan','Shaa','Pei','Haku','Hatsu','Chun'];
var MJ_ZH={m:'万',p:'饼',s:'条'};
function mjFile(t){
  var red=(t===16||t===52||t===88), ty=t>>2;
  var base=MJ_FILE[ty];
  if(red) base=base.replace('5','-Dora');
  return base+'.svg';
}
function mjTileName(t){
  var ty=t>>2, red=(t===16||t===52||t===88);
  var n=(ty<9)?(ty+1):(ty<18)?(ty-8):(ty<27)?(ty-17):['东','南','西','北','白','发','中'][ty-27];
  if(ty>26) return n;
  return n+(red?'0':MJ_ZH['mps'[Math.floor(ty/9)]]);
}
function mjTile(t,cls,riichi){
  return '<span class="mtile '+(cls||'')+(riichi?' riichi':'')+'" data-mtile="'+t+'">'
    +'<img src="vendor/mahjong/'+mjFile(t)+'" alt=""></span>';
}
function mjMeldsHtml(list){
  if(!list||!list.length) return '';  /* P5：没有副露就别画一个空容器 */
  return '<div class="mmelds">'+(list||[]).map(function(m){
    return '<span class="mmeld">'+m.tiles.map(function(t){ return mjTile(t,'sm'); }).join('')+'</span>';
  }).join('')+'</div>';
}
function mjStopPoll(){ if(MJ.poll){ clearInterval(MJ.poll); MJ.poll=null; } }
function mjSave(){ try{ localStorage.setItem('gq-mj',JSON.stringify({room:MJ.room,token:MJ.token})); }catch(e){} }
function mjLoad(){ var s=null; try{ s=JSON.parse(localStorage.getItem('gq-mj')||'null'); }catch(e){} MJ.room=(s&&s.room)||null; MJ.token=(s&&s.token)||null; }
function mjFetch(){
  roomPollSafe('/api/mj/state?room='+encodeURIComponent(MJ.room)+'&token='+encodeURIComponent(MJ.token||''),function(d,gone){
    if(gone){ MJ.room=null;MJ.token=null;mjSave();awayClear('mj');renderMj();roomStatus('mjStatus','上次的房间已经过期了',true); return; }
    if(d) mjApply(d.state);
  });
}
function mjStartPoll(){
  mjStopPoll();
  MJ.poll=setInterval(function(){
    if(S.view!=='mj'||document.hidden) return;
    mjFetch();
  },700);
}
function mjApply(st){
  MJ.view=st;
  // 自己的手牌变了就清空选中（被代打/自动变化时防误打）
  var hand=(st.you&&st.you.hand)||[];
  if(MJ.sel!=null&&hand.indexOf(MJ.sel)<0&&st.you&&st.you.drawn!==MJ.sel) MJ.sel=null;
  mjRender();
}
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
  return '<span class="rchip'+(s.left?' dead':(s.here?'':' off'))+'">'
    +(s.here?'':'<i></i>')+avImg(s.av,s.name)+esc(s.name)
    +(bits.length?'<b style="font-weight:600">· '+bits.join(' · ')+'</b>':'')+'</span>';
}
function mjTimerSec(ms){
  var st=MJ.view;
  if(!st||!ms) return null;
  return Math.max(0, Math.ceil((ms-st.serverNow)/1000));
}
function mjRender(){
  var st=MJ.view, p=$('mjPanel');
  if(!st||!p) return;
  var host=$('mjGame');
  if(!st.status||st.status==='lobby'){
    var html=roomTopHtml('mj',st)
      +'<div class="ddz-seatline">'+st.seats.map(mjSeatLine).join('')+'</div>';
    if(st.host){
      html+='<div class="g-actions" style="justify-content:flex-start;margin:14px 0"><button class="btn primary" data-mjact="start">开局 →</button></div>';
      if(st.seats.length<4) html+='<div class="hint" style="margin-bottom:14px">麻将要 4 个人，还差 '+(4-st.seats.length)+' 位。甩房号给群友。</div>';
    } else {
      html+='<div class="hint" style="margin-bottom:14px">等房主开局（4 人齐了就能开）。</div>';
    }
    html+='<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-mjact="exit">退出房间</button></div>';
    host.innerHTML=html; mjBind(); return;
  }
  if(st.phase==='over'){
    var html2=roomTopHtml('mj',st)
      +'<div class="solo-result" style="text-align:left"><div class="tag">半庄终了 · '+esc(st.handLabel||'')+'</div>'
      +st.standings.map(function(s){ return '<div class="d-item"><b>'+s.rank+'. '+esc(s.name)+'</b>'+s.pts+' 点</div>'; }).join('')
      +(st.host?'<div class="g-actions" style="margin-top:14px;justify-content:flex-start"><button class="btn primary" data-mjact="start">再来一局 →</button></div>'
               :'<div class="hint" style="margin-top:10px;display:block">等房主开下一局</div>')
      +'</div>'
      +'<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-mjact="exit">退出房间</button></div>';
    host.innerHTML=html2; mjBind(); return;
  }
  // ---- 对局中：一张牌桌，首焦=「轮到谁」，次焦=「我该点哪张」（P2/P13） ----
  // turn 文本直接拼进 HTML，不再先查 DOM 再写：刷新 / 中途进房的首帧也能显示
  var you=st.you||{}, mySeat=you.seat;
  var hasHand=(mySeat!=null&&you.hand);
  var secs=hasHand?mjTimerSec(you.turnEndsAt):null;
  var turnTxt='<b>'+esc(st.turnName||'')+'</b> 行动中'
    +(secs!=null&&you.isTurn?(' · '+secs+'s'):'')
    +(hasHand?'':'（观战位）');
  var html=roomTopHtml('mj',st)
    +'<div class="tbl">'
    +'<div class="tbl-top"><span class="tbl-round">'+esc(st.handLabel||'')+'</span>'
    +'<div class="tbl-meta"><span>表宝牌</span>'+(st.dora||[]).map(function(t){ return mjTile(t,'sm'); }).join('')
    +'<span>供托 '+st.kyoutaku+' · 余 '+st.wallLeft+' 张</span></div></div>'
    +'<div class="tbl-turn">'+turnTxt+'</div>'
    +'<div class="tbl-seats">'+st.seats.map(mjSeatLine).join('')+'</div>'
    +'<div class="mj-opps">';
  // 其他三家：并排三列；没牌可看时只留一条虚线，不画空框（P5）
  st.seats.forEach(function(s,i){
    if(i===mySeat) return;
    var empty=!(s.melds&&s.melds.length)&&!(s.river&&s.river.length);
    html+='<div class="mseat'+(empty?' is-empty':'')+'"><b>'+esc(s.name)+'</b><span class="hint"> · '+s.nHand+' 张</span>'
      +mjMeldsHtml(s.melds)
      +'<div class="mriver">'+s.river.map(function(t,j){ return mjTile(t,'river',s.riverRiichi.indexOf(j)>=0); }).join('')+'</div></div>';
  });
  html+='</div>';
  if(hasHand){
    html+='<div class="mj-self">'
      +mjMeldsHtml(st.seats[mySeat].melds)
      +'<div class="mriver">'+st.seats[mySeat].river.map(function(t,j){
        return mjTile(t,'river',st.seats[mySeat].riverRiichi.indexOf(j)>=0);
      }).join('')+'</div>'
      +'<div class="mhand">'+you.hand.map(function(t){
        return mjTile(t,'hand'+(you.isTurn?'':' lock'),MJ.sel===t);
      }).join('')
      +(you.drawn!=null?mjTile(you.drawn,'hand drawn'+(you.isTurn?'':' lock'),MJ.sel===you.drawn):'')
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
    html+='<div class="tbl-actions">'+bar+'</div></div>';
  } else {
    html+='<div class="tbl-hint">观战位：看得到牌河，看不到任何人的手牌。</div>';
  }
  html+='</div>'
    +'<div class="g-chat" id="mLog">'+(st.log||[]).map(function(l){ return '<div class="hint" style="display:block">'+esc(l)+'</div>'; }).join('')+'</div>';
  html+='<div class="g-actions" style="justify-content:flex-start;align-items:center;gap:12px">'
    +'<button class="btn ghost small" data-mjact="exit">暂离牌桌</button>'
    +'<span class="hint" style="font-size:12px">座位和手牌留着，回来接着打</span></div>';
  host.innerHTML=html;
  mjBind();
}
function mjBind(){
  Array.prototype.forEach.call(document.querySelectorAll('[data-mjact]'),function(b){
    var act=b.getAttribute('data-mjact');
    b.onclick=function(){
      if(act==='start'){ roomPost('/api/mj/start',{room:MJ.room,token:MJ.token},function(err,d){ if(err) roomStatus('mjStatus',err,true); else if(d.state) mjApply(d.state); }); }
      else if(act==='discard'){ if(MJ.sel!=null) mjAct({kind:'discard',tile:MJ.sel}); }
      else if(act==='riichi'){ if(MJ.sel!=null) mjAct({kind:'riichi',tile:MJ.sel}); }
      else if(act==='tsumo'){ mjAct({kind:'tsumo'}); }
      else if(act==='nine'){ mjAct({kind:'nine'}); }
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
  Array.prototype.forEach.call(document.querySelectorAll('[data-mjkakan]'),function(b){
    b.onclick=function(){ mjAct({kind:'kakan',tile:parseInt(b.getAttribute('data-mjkakan'),10)}); };
  });
  // 点牌选中（手牌 + 摸牌）
  Array.prototype.forEach.call(document.querySelectorAll('.mhand .mtile[data-mtile]'),function(el){
    el.onclick=function(){
      var t=parseInt(el.getAttribute('data-mtile'),10);
      MJ.sel=(MJ.sel===t)?null:t;
      Array.prototype.forEach.call(document.querySelectorAll('.mhand .mtile'),function(x){
        x.classList.toggle('sel',parseInt(x.getAttribute('data-mtile'),10)===MJ.sel);
      });
      var btn=document.querySelector('[data-mjact="discard"]');
      if(btn){ btn.disabled=(MJ.sel==null); btn.textContent='打 '+(MJ.sel!=null?mjTileName(MJ.sel):'…'); }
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
function renderMj(){
  var p=$('mjPanel');
  mjLoad(); mjStopPoll(); MJ.key=''; MJ.sel=null;
  var q=roomUrlCode('mj');
  if(!MJ.room){
    p.innerHTML=roomLobbyHtml({title:'璃魂麻将',pfx:'mj',
      sub:'4 人半庄（东1–南4），25000 点起：立直、赤宝、里宝、供托、本场全都有。役种和点数由经过对局验证的开源引擎算，牌山只在服务端。掉线的座位自动摸切、鸣牌自动过，回来即接管。终局顺位 +10/+6/+3/+1，每天前 6 场记分。',
      urlCode:q, backHtml:awayBanner('mj'),
      lb:{rows:'mjRows',title:'璃魂头名榜',sub:'生涯半庄头名'}});
    $('mjCreate').onclick=mjCreate; $('mjJoin').onclick=mjJoin;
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
  p.innerHTML='<div id="mjGame"></div><div class="composer-status" id="mjStatus"></div>';
  mjFetch();
  mjStartPoll();
}
function roomPollSafe(url,cb){
  fetch(url)
    .then(function(r){ if(r.status===404) throw {gone:true}; return r.json(); })
    .then(function(d){ cb(d,false); })
    .catch(function(e){ cb(null,!!(e&&e.gone)); });
}
/* ---------- profile / leaderboards / reports ---------- */
function fetchReports(){
  fetch('/api/reports').then(function(r){ return r.json(); }).then(function(d){
    var reps=d.reports||[], box=$('reportStrip');
    if(!box) return;
    box.innerHTML=(reps.length?'<div class="feed-head"><span class="tag">群内战报</span></div>':'')
      +reps.slice().reverse().map(function(x){
        var txt='<span class="feed-text'+(x.pid?' pub':'')+'"'+(x.pid?' data-pub="'+esc(x.pid)+'"':'')+'>'+esc(x.txt)+'</span>';
        return '<div class="feed-item"><span class="msg-no">'+esc(x.t)+'</span>'+txt+'</div>';
      }).join('');
  }).catch(function(){});
}
function loadLeaderboard(board,elId,fmt){
  var el=$(elId); if(!el) return;
  fetch('/api/leaderboard?board='+board).then(function(r){ return r.json(); }).then(function(d){
    var rows=d.rows||[];
    el.innerHTML=rows.length?rows.map(function(x,i){ return fmt(x,i); }).join(''):'<div class="empty">还没有数据，等着被写上第一批。</div>';
  }).catch(function(){ el.innerHTML='<div class="hint">榜单加载失败</div>'; });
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
      var nm=x.pid?'<span class="pub" data-pub="'+esc(x.pid)+'">'+esc(x.name)+'</span>':esc(x.name);
      return '<div class="pts-row'+(mine?' mine':'')+'" title="图鉴 '+(x.cards||0)+' / 46 张">'
        +'<span class="pts-rank">'+pad(i+1,2)+'</span>'
        +'<div class="pts-main"><div class="pts-line"><span class="pts-name">'+nm
        +(mine?'<i class="pts-you">你</i>':'')+'</span><b class="pts-val">'+(x.pts||0)+'</b></div>'
        +'<div class="pts-track"><span class="pts-bar'+cls+'" style="width:'+w+'%"></span></div></div></div>';
    }).join('');
    if(myRank>0){
      html+='<div class="pts-me">你 · 第 '+myRank+' 名 · '
        +(myRank===1?'榜首稳住':('距榜首还差 '+Math.max(0,rows[0].pts-myPts)+' 分'))+'</div>';
    } else if(myId){
      html+='<div class="pts-me">你还没进前十 · 再攒 '+Math.max(1,rows[rows.length-1].pts+1)+' 分上榜</div>';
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
    if(npOn) chips+='<span class="mychip npchip">铭牌 ×'+npOn+'</span>';
    var achOn=(d.ach||[]).filter(function(a){ return a.unlocked; }).length;
    var achTotal=(d.ach||[]).length;
    var ring='<svg class="myring" viewBox="0 0 36 36" aria-hidden="true">'
      +'<circle cx="18" cy="18" r="15" fill="none" stroke="var(--line)" stroke-width="3"/>'
      +'<circle cx="18" cy="18" r="15" fill="none" stroke="var(--amber)" stroke-width="3"'
      +' pathLength="100" stroke-dasharray="'+pct+' 100" transform="rotate(-90 18 18)" stroke-linecap="round"/></svg>';
    box.innerHTML='<div class="mycard">'
      +'<div class="mycard-top"><span class="mycard-av">'+av+'</span>'
      +'<div class="mycard-id"><div class="mycard-name">'+esc(d.name||'群友')+'</div>'
      +'<div class="mycard-sub">'+(d.quizCard?'称号「'+esc(d.quizCard)+'」':'小测称号还没解锁')+'</div></div></div>'
      +'<div class="mycard-stats"><div class="myring-wrap">'+ring+'<span>'+pct+'%</span></div>'
      +'<div class="mycard-nums"><div class="mycard-num"><b>'+(d.pts||0)+'</b><span>积分</span></div>'
      +'<div class="mycard-num"><b>'+have+'/'+total+'</b><span>图鉴</span></div>'
      +'<div class="mycard-num"><b>'+achOn+'/'+achTotal+'</b><span>成就</span></div></div></div>'
      +(chips?'<div class="mychips">'+chips+'</div>':'')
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
    var st=d.st||{};
    var luckTxt=(d.luck&&d.luck.n>=10)?('欧气指数 '+d.luck.index+'（'+d.luck.n+' 抽 '+d.luck.ssr+' SSR）'):'抽满 10 次解锁非欧鉴定';
    var unlocked=d.ach.filter(function(a){ return a.unlocked; }).length;
    var avTxt=S.MY_COSMETICS.avatar
      ? ('头像 No.'+S.MY_COSMETICS.avatar+'（去图鉴页点贴纸可换）')
      : '头像还没选（图鉴页点已拥有的贴纸可设）';
    p.innerHTML='<div class="rc-label">个人战绩 / 通行证</div>'
      +'<div class="tm-title" style="margin:4px 0 2px"><span class="rc-dot"></span>'+esc(d.name)+'</div>'
      +'<div class="tm-sub">积分 '+d.pts+' · 图鉴 '+d.owned+'/'+d.total+(d.quizCard?' · 称号「'+esc(d.quizCard)+'」':'')+'</div>'
      +'<div class="tm-sub">'+esc(avTxt)+'</div>'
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
      +'<div class="d-list">'
      +'<div class="d-item"><b>五子棋</b> 胜 '+(st.gk_w||0)+' · 负 '+(st.gk_l||0)+' · 平 '+(st.gk_d||0)+'</div>'
      +'<div class="d-item"><b>手速对决</b> 最快 '+(st.duel_best?st.duel_best+' ms':'还没跑过')+'</div>'
      +'<div class="d-item"><b>反应测试</b> 最快 '+(st.rx_best?st.rx_best+' ms':'还没测过')+'</div>'
      +'<div class="d-item"><b>谁是卧底</b> 赢 '+(st.sp_w||0)+' / 玩 '+(st.sp_n||0)+' 局</div>'
      +'<div class="d-item"><b>你画我猜</b> 猜中 '+(st.dw_g||0)+' 次 · 画被猜中 '+(st.dw_p||0)+' 次</div>'
      +'<div class="d-item"><b>数字翻牌记忆</b> 最高 '+(st.chimp_best!=null?st.chimp_best+' 个':'还没玩过')+'</div>'
      +'<div class="d-item"><b>验证码记忆</b> 最高 '+(st.num_best!=null?st.num_best+' 位':'还没玩过')+'</div>'
      +'<div class="d-item"><b>顺序记忆</b> 最高 '+(st.seq_best!=null?st.seq_best+' 步':'还没玩过')+'</div>'
      +'<div class="d-item"><b>扫雷</b> 初 '+(st.mines_best_beg!=null?st.mines_best_beg+'s':'—')+' · 中 '+(st.mines_best_inter!=null?st.mines_best_inter+'s':'—')+' · 高 '+(st.mines_best_exp!=null?st.mines_best_exp+'s':'—')+(st.mines_n?' · 胜率 '+Math.round((st.mines_w||0)*100/st.mines_n)+'%（'+(st.mines_w||0)+'/'+st.mines_n+'）':' 还没排过')+'</div>'
      +tableStatHtml(st)
      +'</div>'
      +'<div class="rc-label" style="margin:18px 0 10px">成就 / '+unlocked+' / '+d.ach.length+'</div>'
      +achSectionHtml(d.ach,true)
      +'<div class="hint" style="margin-top:14px;display:block">统计从 2026-11-05 开始攒，之前的战绩不追溯。</div>';
  });
}

/* ---------- reaction ---------- */
function renderR(){
  var p=$('rPanel'), h='';
  var prog=R.round?'<span class="r-round">'+R.round+' / '+R_ROUNDS+'</span>':'';
  if(R.state==='idle') h='<div class="r-kicker">click to start</div><div class="r-big">'+(R.void?'作废':'—')+'</div><div class="r-tip">'+(R.void?'抢跑超过 5 次，这次成绩作废，点一下从头再来':'连测 '+R_ROUNDS+' 轮取平均，变亮了再点 · 抢跑 '+R.fouls+' 次内不罚')+'</div>';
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
  $('rForm').innerHTML='<div class="r-form"><input id="rName" maxlength="12" placeholder="给这次成绩起个名（最多 12 字）">'
    +'<button class="btn primary" id="rSubmitAvg">平均 '+avg+' ms 上平均榜 →</button>'
    +'<button class="btn" id="rSubmitBest">最快单次 '+best+' ms 上单次榜 →</button>'
    +'<button class="btn" id="rAgain">重测</button></div>'
    +'<div class="composer-status" id="rStatus"></div>';
  $('rSubmitAvg').onclick=function(){ submitScore('avg'); };
  $('rSubmitBest').onclick=function(){ submitScore('best'); };
  $('rAgain').onclick=function(){ $('rForm').innerHTML=''; R.round=0; R.times=[]; R.fouls=0; R.void=false; R.done={}; R.round=1; rStart(); };
  if(S.PASS&&S.PASS.authed&&S.PASS.name) $('rName').value=S.PASS.name;
}
function submitScore(kind){
  var name=$('rName').value.trim();
  if(!name){ setStatus('rStatus','先起个名。','err'); return; }
  var ms=kind==='avg'?rAvg():Math.min.apply(null,R.times);
  apiPost('/api/reaction',{token:R.token,name:name,ms:ms,board:kind,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig})
    .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
    .then(function(res){
      if(!res.ok){ setStatus('rStatus',res.d.error||'没上成榜','err'); return; }
      renderBoards(res.d);
      R.done[kind]=true;
      var gain=res.d.ptsGain||0;
      if(gain){ ptsSet(res.d.pts); toastPts(gain,'反应测试'); }
      setStatus('rStatus','已上'+(kind==='avg'?'平均':'单次')+'榜 · 第 '+res.d.rank+' 名 · 该榜你的最快 '+res.d.best+' ms'+(gain?' · <b>+'+gain+' 分</b>':'')+(R.done.avg&&R.done.best?'':' · 另一个榜还能上'),'ok');
      var b=$(kind==='avg'?'rSubmitAvg':'rSubmitBest'); if(b) b.disabled=true;  // 只锁已上的榜，另一个保持可点
      // token 故意不清：同一轮成绩还要给另一个榜用，双榜都交完或重测时自然作废
    });
}
$('rPanel').onclick=function(){
  if(R.state==='idle'){ R.void=false; R.fouls=0; R.times=[]; R.round=1; rStart(); }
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
      +'<span class="lb-name">'+esc(s.name)+'</span>'
      +'<span class="lb-track"><span class="lb-bar" style="width:'+w+'%"></span></span>'
      +'<span class="lb-ms">'+s.ms+'<small>ms</small></span></div>';
  }).join('');
}
function renderBoards(d){
  d=d||{};
  renderLb(d.scores||[],'lbTotal','lbRows','还没有人上榜，来当第一个。');
  renderLb(d.scoresAvg||[],'lbAvgTotal','lbAvgRows','平均榜还没有人，测满 5 轮来当第一个。');
}

/* ---------- boot ---------- */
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
Promise.all([
  fetch('data/questions.json').then(gjson),
  fetch('data/personalities.json').then(gjson),
  fetch('/api/state').then(gjson),
  fetch('/api/stickers').then(gjson),
  fetch('data/trivia.json').then(gjson).catch(function(){ return []; })
]).then(function(res){
  S.QS=res[0]; S.TYPES=res[1]; S.FEED=res[2].feed||[]; S.HIDDEN=res[2].hidden||[]; S.STICKERS=res[3]; S.TRIVIA=res[4]||[];
  if(res[2].hb){ HB.info=res[2].hb; }
  S.STICKERS.forEach(function(s){ S.STK[s.id]=s; });  // 必须先填图鉴再渲染首页，否则首屏留言的表情全部查不到
  if(S.POOLS) setPool(S.GPOOL);   // 图鉴表就绪后重画池预览（loadPools 先到时 STK 还是空的，预览会渲染成空串）
  S.TYPES.forEach(function(t){ S.scores[t.id]=0; });
  loadOwned(); quizHome(); renderR(); renderFoot(); renderDex(); gInit(); renderRooms();
  showView(G.urlCode?'gomoku':(RINV.spy?'spy':(RINV.draw?'draw':(RINV.duel?'duel':(RINV.ddz?'ddz':(RINV.mj?'mj':'home'))))));
  window.addEventListener('resize',drwResize); // bound once here, not per renderDraw
  passBoot();
  fetchReports();
  setInterval(hbLoop,10000);  // 全局心跳：在线计数 + 红包情报 + 房间大厅，10 秒一拍
}).catch(function(e){
  $('quizMain').innerHTML='<div class="err">数据加载失败，请确认是通过 app.py 启动的服务访问：'+esc(e.message)+'</div>';
});
function passBoot(){
  var p=null;
  try{ p=JSON.parse(localStorage.getItem('gq-pass')||'null'); }catch(e){}
  apiPost('/api/pass/boot',{pass:p&&p.id,sig:p&&p.sig})
    .then(function(r){ return r.json(); })
    .then(function(d){
      var same=(p&&p.id)===d.pass;
      S.PASS={id:d.pass,sig:d.sig,name:same&&p.name,uid:same&&p.uid,authed:!!(same&&p.authed)};
      try{ localStorage.setItem('gq-pass',JSON.stringify(S.PASS)); }catch(e){}
      ptsSet(d.pts||0);
      if(d.bonus) toastPts(d.bonus,'每日签到');
      if(d.owned){ S.owned={}; d.owned.forEach(function(id){ S.owned[id]=1; }); saveOwned(); renderDex(); }
      authChip();
      if(S.view==='home'){ renderMyCard(); renderPtsBoard(); }  // PASS 就绪后重画档案卡与「你」的名次
      hbLoop();  // 通行证就绪：立刻带上心跳拉一次红包情报和房间大厅
      if(S.view==='gomoku'&&G.urlCode) gAutoJoin(G.urlCode);  // 链接带房间号：自动进房
      autoRoomJoin();  // spy/draw/duel 邀请链接同款：boot 完自动进房
    })
    .catch(function(){ if(!S.PASS) S.PASS={id:null,sig:null,name:null,uid:null,authed:false}; authChip(); });  // boot 挂了也要把顶栏按钮亮出来
}
function autoRoomJoin(){
  // spy/draw/duel 邀请链接：boot 完成后自动进房（一次性的 RINV 已被 gInit 清出地址栏）
  ['spy','draw','duel'].some(function(g){
    if(RINV[g] && S.view===g){ roomAutoJoin(g, RINV[g]); delete RINV[g]; return true; }
    return false;
  });
}
function roomAutoJoin(game, code){
  var name=presetName()||('群友'+(10+Math.floor(Math.random()*90)));
  var map={
    spy:{url:'/api/spy/join',ok:function(d){ SPY.room=d.room; SPY.token=d.token; spySave(); renderSpy();
          if(d.spectator) roomStatus('spyStatus','局已经开了或人满了，你现在是观战位'); }},
    draw:{url:'/api/draw/join',ok:function(d){ DRW.room=d.room; DRW.token=d.token; drwSave(); renderDraw();
          if(d.spectator) roomStatus('drawStatus','局已经开了或人满了，你现在是观战位'); }},
    duel:{url:'/api/duel/join',ok:function(d){ DUL.room=d.room; DUL.token=d.token; dulSave(); renderDuel(); }},
    ddz:{url:'/api/ddz/join',ok:function(d){ DDZ.room=d.room; DDZ.token=d.token; ddzSave(); renderDdz();
          if(d.spectator) roomStatus('ddzStatus','局已经开了或人满了，你现在是观战位'); }},
    mj:{url:'/api/mj/join',ok:function(d){ MJ.room=d.room; MJ.token=d.token; mjSave(); renderMj();
          if(d.spectator) roomStatus('mjStatus','局已经开了或人满了，你现在是观战位'); }}
  };
  var cfg=map[game];
  roomPost(cfg.url,{room:code,name:name,pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus(game+'Status','自动进房失败：'+err,true); return; }
    cfg.ok(d);
  });
}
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
function ptsSet(v){
  S.PTS=v;
  var pill=$('ptsPill');
  if(pill){ pill.hidden=false; $('ptsVal').textContent=S.PTS; }
}
function authChip(){
  var el=$('authChip'); if(!el) return;
  el.hidden=false;
  el.textContent=(S.PASS&&S.PASS.authed)?S.PASS.name:'游客 · 登录';
}
$('authChip').onclick=openPassModal;
function passSave(){ try{ localStorage.setItem('gq-pass',JSON.stringify(S.PASS)); }catch(e){} }
function openPassModal(){
  var m=$('typeModal');
  if(S.PASS&&S.PASS.authed){
    m.innerHTML='<div class="tm-card"><button class="tm-close" id="pmClose">×</button>'
      +'<div class="rc-label">通行证 / 已登录</div>'
      +'<div class="tm-title"><span class="rc-dot"></span>'+esc(S.PASS.name||'')+'</div>'
      +'<div class="tm-sub">ID：'+esc(S.PASS.uid||'')+' · 积分 '+S.PTS+' · 图鉴 '+Object.keys(S.owned).length+' / '+S.STICKERS.length+' 张</div>'
      +'<div class="tm-foot">同一 ID 在别的浏览器登录，积分和图鉴都会跟过去。</div>'
      +'<div class="result-actions"><button class="btn" id="pmProfile">查看我的战绩</button><button class="btn" id="pmLogout">退出登录（积分留在这台浏览器）</button></div></div>';
    m.hidden=false;
    $('pmClose').onclick=closeTypeDetail;
    $('pmProfile').onclick=function(){ closeTypeDetail(); showView('profile'); };
    $('pmLogout').onclick=function(){
      S.PASS.authed=false; S.PASS.name=null; S.PASS.uid=null; passSave(); authChip();
      closeTypeDetail();
    };
    return;
  }
  m.innerHTML='<div class="tm-card"><button class="tm-close" id="pmClose">×</button>'
    +'<div class="rc-label">通行证 / 登录</div>'
    +'<div class="tm-title">登录或注册</div>'
    +'<div class="tm-sub">不登录也能玩，积分锁在这台浏览器上；登录后跨浏览器跟着你。现有积分和图鉴会自动绑进账号，一点不丢。</div>'
      +'<div class="pm-form">'
      +'<input id="pmId" maxlength="16" placeholder="ID（英文/数字/下划线，3-16 位）" autocomplete="username">'
      +'<input id="pmPw" type="password" maxlength="64" placeholder="密码（至少 6 位）" autocomplete="current-password">'
      +'<input id="pmName" maxlength="12" placeholder="用户名（群里怎么称呼你）" autocomplete="nickname" hidden>'
      +'<div class="pm-row"><button class="btn primary" id="pmGo">登录</button>'
      +'<button class="btn" id="pmToggle">没有账号？注册 →</button>'
      +'<button class="btn ghost" id="pmProfile">先看看我的战绩</button></div>'
      +'<div class="composer-status" id="pmStatus"></div></div>'
      +'<div class="tm-foot">密码只存哈希。ID 不区分大小写。忘密码没有自助找回，找站长。</div></div>';
  m.hidden=false;
  var reg=false;
  $('pmClose').onclick=closeTypeDetail;
  $('pmProfile').onclick=function(){ closeTypeDetail(); showView('profile'); };
  $('pmToggle').onclick=function(){
    reg=!reg;
    $('pmName').hidden=!reg;
    $('pmGo').textContent=reg?'注册':'登录';
    $('pmToggle').textContent=reg?'已有账号？去登录 →':'没有账号？注册 →';
  };
  $('pmGo').onclick=function(){
    var id=$('pmId').value.trim(), pw=$('pmPw').value, name=$('pmName').value.trim();
    var body={id:id,password:pw};
    if(reg){
      body.name=name;
      body.link=true;
      if(S.PASS){ body.pass=S.PASS.id; body.sig=S.PASS.sig; }
    }
    apiPost(reg?'/api/auth/register':'/api/auth/login',body)
      .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
      .then(function(res){
        if(!res.ok){ setStatus('pmStatus',res.d.error||'没成','err'); return; }
        S.PASS={id:res.d.pass,sig:res.d.sig,name:res.d.name,uid:res.d.id,authed:true};
        passSave(); authChip(); closeTypeDetail(); passBoot();
        setStatus('pmStatus','','ok');
      })
      .catch(function(){ setStatus('pmStatus','连不上了，稍后再试','err'); });
  };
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
