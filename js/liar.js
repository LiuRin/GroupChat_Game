/* 骗子酒馆：服务端管规则与私密牌，前端只管选牌、轮询和展示 */
import { $, esc, toastGrant } from './core.js';
import { S } from './store.js';
import { roomPollSafe, roomPost, roomStatus, roomUrlCode, roomLobbyHtml, roomTopHtml,
         avImg, seatNameHtml, awaySave, awayLoad, awayClear, awayBack, awayAbandon, presetName } from './room.js';

var LIAR={room:null,token:null,view:null,poll:null,sel:[],key:'',pending:false,gainToasted:false};

function liarSave(){
  try{ localStorage.setItem('gq-liar',JSON.stringify({room:LIAR.room,token:LIAR.token})); }catch(e){}
}
function liarLoad(){
  var s=null;
  try{ s=JSON.parse(localStorage.getItem('gq-liar')||'null'); }catch(e){}
  LIAR.room=s&&s.room; LIAR.token=s&&s.token;
}
function liarStopPoll(){
  if(LIAR.poll){ clearInterval(LIAR.poll); LIAR.poll=null; }
}
function liarFetch(){
  var room=LIAR.room, token=LIAR.token;
  roomPollSafe('/api/liar/state?room='+encodeURIComponent(room)+'&token='+encodeURIComponent(token||''),function(d,gone){
    if(LIAR.room!==room||LIAR.token!==token) return;
    if(gone){
      LIAR.room=null; LIAR.token=null; liarSave(); awayClear('liar'); renderLiar();
      roomStatus('liarStatus','上次的牌桌已经散了',true); return;
    }
    if(d&&d.state) liarApply(d.state);
  });
}
function liarApply(st){
  if(LIAR.view&&st.Revision<LIAR.view.Revision) return;
  if(!LIAR.view||LIAR.view.Round!==st.Round||LIAR.view.Phase!==st.Phase) LIAR.sel=[];
  LIAR.view=st;
  if(st.Phase==='over'){
    if(st.You&&st.You.Gain&&!LIAR.gainToasted){ LIAR.gainToasted=true; toastGrant(st.You.Gain,'骗子酒馆',st.You.Hardship); }
  } else LIAR.gainToasted=false;
  var hand=st.You?st.You.Hand:[];
  LIAR.sel=LIAR.sel.filter(function(c){ return hand.indexOf(c)>=0; });
  // 没有玩法变化时只改秒数，保留键盘焦点和正在点的牌
  var key=JSON.stringify([st.Revision,st.Players,st.Host,st.You,LIAR.sel,LIAR.pending]);
  if(key!==LIAR.key){ LIAR.key=key; liarRender(); }
  var end=st.Phase==='reveal'?st.RevealEndsAt:st.TurnEndsAt;
  var timer=$('liarTimer');
  if(timer) timer.textContent=end?Math.max(0,Math.ceil((end-st.ServerNow)/1000))+'s':'—';
}
function liarRank(c){ return c<18?['A','K','Q'][Math.floor(c/6)]:'Joker'; }
function liarCard(c,selected,readOnly){
  var rank=liarRank(c), joker=rank==='Joker';
  return '<button type="button" class="pcard liar-card'+(joker?' red':'')+(selected?' sel':'')+'"'
    +(readOnly?' disabled':' data-licard="'+c+'" aria-pressed="'+selected+'"')
    +' aria-label="'+(joker?'Joker 万能牌':rank)+'"><b>'+(joker?'★':rank)+'</b><i>'+(joker?'万能':'♠')+'</i></button>';
}
function liarPublic(p){ return {name:p.Name,av:p.Avatar,pid:p.Pid,np:p.Nameplate}; }
function liarSeats(st){
  return '<div class="liar-seats">'+st.Players.map(function(p){
    var me=st.You&&st.You.Seat===p.Seat, turn=st.Phase==='playing'&&st.TurnSeat===p.Seat;
    var pub=liarPublic(p), chambers='';
    for(var i=0;i<6;i++) chambers+='<i class="'+(i<p.Shots?'spent':'')+'"></i>';
    return '<div class="opp liar-seat'+(me?' me':'')+(turn?' liar-turn':'')+(!p.Alive?' liar-dead':'')+'">'
      +'<div class="opp-head">'+avImg(pub.av,pub.name)+'<span class="opp-name">'+seatNameHtml(pub)+'</span>'
      +'<span class="opp-tag">'+(!p.Alive?'出局':(me?'你':(p.Left?'暂离':(p.Here?'在线':'离线'))))+'</span></div>'
      +'<div class="opp-sub">'+(st.Status==='lobby'?'已入座':(!p.Alive?'这局先看戏':(turn?'正在行动 · ':'' )+p.CardCount+' 张手牌'))+'</div>'
      +'<div class="liar-cylinder" aria-label="已击发 '+p.Shots+' 次，共六膛">'+chambers+'<span>'+p.Shots+' / 6 已击发</span></div></div>';
  }).join('')+'</div>';
}
function liarReveal(st){
  var r=st.Reveal;
  if(!r) return '';
  return '<div class="liar-reveal'+(r.Dead?' hit':'')+'" role="status">'
    +'<div class="tag">翻牌验真</div><p><b>'+esc(st.Players[r.CallerSeat].Name)+'</b> 质疑 <b>'+esc(st.Players[r.OwnerSeat].Name)+'</b></p>'
    +'<div class="liar-shown">'+r.Cards.map(function(c){ return liarCard(c,false,true); }).join('')+'</div>'
    +'<p>'+(r.Honest?'全是真牌，质疑失败':'有假牌，抓到了')+'</p>'
    +'<div class="liar-drum" aria-hidden="true">'+[0,1,2,3,4,5].map(function(i){ return '<i style="--chamber:'+i+'"></i>'; }).join('')+'</div>'
    +'<div class="liar-verdict"><b>'+esc(st.Players[r.LoserSeat].Name)+'</b> · 第 '+r.Shot+' 次击发<br>'
    +'<strong>'+(r.Dead?'砰！出局':'咔哒，空膛')+'</strong></div></div>';
}
function liarRender(){
  var st=LIAR.view, host=$('liarGame');
  if(!host) return;
  var active=st.Phase==='playing', me=st.You, myTurn=active&&me&&me.IsTurn;
  var canPlay=myTurn&&!st.MustChallenge, canChallenge=me&&me.CanChallenge, pending=LIAR.pending?' disabled':'';
  var html=roomTopHtml('liar',{code:st.Code})+'<div class="tbl liar-table">'
    +'<div class="tbl-top"><span class="tbl-round">'+(st.Status==='lobby'?'等群友入座':'第 '+st.Round+' 轮')+'</span>'
    +'<span class="tbl-meta">2～4 人 · 胜者基础 +8 分</span></div>'+liarSeats(st);
  if(st.Status==='lobby'){
    html+='<div class="liar-wait"><span class="tag">LIAR’S TABLE</span><h3>人到齐了，就开这桌</h3>'
      +'<p>现在 '+st.Players.length+' / 4 人，至少 2 人就能开。局中加入的群友坐观战位。</p></div>'
      +'<div class="tbl-actions">'+(st.Host?'<button class="btn primary" data-liact="start"'+(st.Players.length<2?' disabled':pending)+'>开局 →</button>':'<span class="hint">等房主开局</span>')
        +(st.Host&&st.Players.length<2?'<span class="hint" style="flex-basis:100%">还差 '+(2-st.Players.length)+' 人才能开局（至少 2 人）</span>':'')+'</div>';
  } else {
    html+='<div class="liar-center"><span class="tag">这一桌，都是</span><strong class="liar-rank">'+st.TableRank+'</strong>'
      +'<span class="tbl-meta">Joker 也算真牌</span></div>';
    if(st.Reveal) html+=liarReveal(st);
    if(active){
      html+='<div class="liar-last">'+(st.Last
        ?'<b>'+esc(st.Players[st.Last.Seat].Name)+'</b> 扣下 <b>'+st.Last.Count+'</b> 张，声称都是 <b>'+st.TableRank+'</b>'
        :'新一轮，先出 1～3 张牌，可以说谎')+'</div>';
      if(me&&st.Players[me.Seat].Alive){
        html+='<div class="liar-hand" role="group" aria-label="你的手牌">'+me.Hand.map(function(c){
          return liarCard(c,LIAR.sel.indexOf(c)>=0,!canPlay||LIAR.pending);
        }).join('')+'</div><div class="tbl-swipe">'+(me.Hand.length?'选 1～3 张扣下，只验被质疑的上一手':'你已出完手牌，仍可质疑其他人的上一手')+'</div>';
      }
      var note=myTurn?(st.MustChallenge?'只剩你有牌，必须质疑上一手':(canChallenge?'轮到你，出牌或质疑上一手':'轮到你出牌'))
        :'等 '+st.Players[st.TurnSeat].Name+' 行动'+(canChallenge?'，你也可以质疑上一手':'');
      html+='<div class="tbl-actions"><div class="act-btns">';
      if(canPlay) html+='<button class="btn primary" data-liact="play"'+(!LIAR.sel.length?' disabled':pending)+'>扣下 '+LIAR.sel.length+' 张 '+st.TableRank+'</button>';
      if(canChallenge) html+='<button class="btn'+(!myTurn||st.MustChallenge?' primary':'')+'" data-liact="challenge"'+pending+'>你骗人！翻牌</button>';
      if(myTurn&&LIAR.sel.length) html+='<button class="btn ghost small" data-liact="clear"'+pending+'>重选</button>';
      html+='</div><div class="act-side"><span class="act-timer" id="liarTimer"></span><span class="act-note">'+esc(note)+'</span></div></div>';
    } else if(st.Phase==='reveal'){
      html+='<div class="tbl-actions"><span class="act-note">判罚结束后，幸存者重新发牌</span><span class="act-timer" id="liarTimer"></span></div>';
    } else if(st.Phase==='over'){
      html+='<div class="liar-wait" role="status"><span class="tag">最后的赢家</span><h3>'+esc(st.Players[st.WinnerSeat].Name)+'</h3><p>这桌的谎话，先讲到这里</p></div>'
        +(me?'<p class="tbl-hint">本局到账 <b>+'+me.Gain+' 分</b>'+(me.Hardship?' · 今日收益已降速':'')+'</p>':'')
        +(st.Host?'<div class="tbl-actions"><button class="btn primary" data-liact="start"'+pending+'>再来一局 →</button></div>':'<p class="tbl-hint">等房主再开一局</p>');
    }
    if(!me) html+='<p class="tbl-hint">你在观战位，可以看出牌与判罚，手牌只有本人能看</p>';
  }
  html+='</div>';
  if(st.Log.length) html+='<div class="tbl-log"><div class="tbl-log-h">本局战报</div><div class="tbl-log-grid">'
    +st.Log.slice().reverse().map(function(line){ return '<div class="log-item"><span class="log-dot"></span><span>'+esc(line)+'</span></div>'; }).join('')+'</div></div>';
  html+='<div class="g-actions liar-leave"><button class="btn ghost small" data-liact="exit"'+pending+'>'
    +(st.Status==='playing'&&st.Phase!=='over'&&me?'暂离牌桌':'退出房间')+'</button>'
    +(st.Status==='playing'&&st.Phase!=='over'&&me?'<span class="hint">座位留着，超时会自动出牌</span>':'')+'</div>';
  host.innerHTML=html;
}
function liarRequest(action){
  LIAR.pending=true; LIAR.key=''; liarApply(LIAR.view);
  var room=LIAR.room, token=LIAR.token;
  roomPost('/api/liar/'+action,{room:room,token:token,Revision:LIAR.view.Revision,Cards:LIAR.sel.slice()},function(err,d){
    LIAR.pending=false;
    if(LIAR.room!==room||LIAR.token!==token) return;
    if(!err) LIAR.sel=[];
    LIAR.key=''; liarApply(d&&d.state?d.state:LIAR.view);
    roomStatus('liarStatus',err||'',!!err);
  });
}
function liarExit(){
  var st=LIAR.view, live=st.Status==='playing'&&st.Phase!=='over'&&st.You;
  roomPost('/api/room/leave',{game:'liar',room:LIAR.room,token:LIAR.token,mode:live?'passive':'active'},function(){});
  if(live) awaySave('liar',LIAR.room,LIAR.token,st.Players[st.You.Seat].Name);
  else{ awayAbandon('liar',LIAR.room); LIAR.token=null; }
  LIAR.room=null; liarSave(); renderLiar();
}
document.addEventListener('click',function(e){
  var card=e.target.closest('[data-licard]');
  if(card&&!card.disabled){
    var c=Number(card.getAttribute('data-licard')), i=LIAR.sel.indexOf(c);
    if(i>=0) LIAR.sel.splice(i,1);
    else if(LIAR.sel.length<3) LIAR.sel.push(c);
    else{ roomStatus('liarStatus','一次最多扣 3 张',true); return; }
    var st=LIAR.view; LIAR.key=''; liarApply(st);
    var selected=document.querySelector('[data-licard="'+c+'"]');
    if(selected) selected.focus({preventScroll:true});
    return;
  }
  var b=e.target.closest('[data-liact]');
  if(!b||b.disabled||LIAR.pending) return;
  var act=b.getAttribute('data-liact');
  if(act==='exit') liarExit();
  else if(act==='clear'){ LIAR.sel=[]; LIAR.key=''; liarApply(LIAR.view); }
  else liarRequest(act);
});
function liarEnter(create){
  var name=$('liarName').value.trim(), code=$('liarCode').value.trim();
  if(!name){ roomStatus('liarStatus','先起个名',true); return; }
  if(!create&&!/^\d{4}$/.test(code)){ roomStatus('liarStatus','房间号是 4 位数字',true); return; }
  roomPost('/api/liar/'+(create?'create':'join'),{room:code,name:name,token:LIAR.token||'',pass:S.PASS&&S.PASS.id,sig:S.PASS&&S.PASS.sig},function(err,d){
    if(err){ roomStatus('liarStatus',err,true); return; }
    LIAR.room=d.room; LIAR.token=d.token||null; liarSave();
    if(!d.spectator) awayAbandon('liar',d.room);
    renderLiar();
    if(d.spectator) roomStatus('liarStatus','这桌已经开局或满员，你先坐观战位');
  });
}
function renderLiar(){
  liarStopPoll(); liarLoad(); LIAR.view=null; LIAR.sel=[]; LIAR.key='';
  var p=$('liarPanel');
  if(!LIAR.room){
    var q=roomUrlCode('liar'), away=awayLoad('liar');
    var banner=away?'<div class="g-away"><span class="txt">上一桌 <b>'+esc(away.room)+'</b> 还留着座位</span><button class="btn small" id="liarBack">回到牌桌 →</button><button class="btn ghost small" id="liarGiveUp">放弃座位</button></div>':'';
    p.innerHTML=roomLobbyHtml({title:'骗子酒馆',pfx:'liar',urlCode:q,backHtml:banner,
      sub:'2～4 人，轮流扣牌说谎，其他存活玩家都能质疑翻牌。六膛一发，最后活着的人赢。'})
      +'<details class="liar-rules"><summary>第一次来？看看桌规</summary><ol><li>每轮桌面指定 A、K 或 Q，每人 5 张；Joker 是万能牌</li><li>轮到你，扣出 1～3 张，声称都是桌面牌，可以掺假</li><li>除出牌者本人外，所有存活玩家都能质疑上一手，空手也可以；多人同时质疑时先到生效，有假牌罚对方，全是真牌只罚发起者</li><li>判罚自动击发虚拟左轮，六膛一发，不重新转轮，跨轮保留击发次数</li><li>命中出局，幸存者重新发牌；最后存活者赢整局</li><li>出完牌本轮跳过，只剩一人有牌时必须质疑；30 秒超时自动出 1 张或执行强制质疑</li></ol><p class="hint">胜者基础 +8 分，败方不扣分；每日前 10 次获胜按正常奖励，之后收益降速，实际到账遵循全站收益曲线。成就可在个人资料查看，想诈唬就去群里喊话</p></details>';
    $('liarCreate').onclick=function(){ liarEnter(true); };
    $('liarJoin').onclick=function(){ liarEnter(false); };
    $('liarName').value=presetName();
    if(q) $('liarCode').value=q;
    if(away){
      $('liarBack').onclick=function(){ awayBack('liar','liarStatus',function(r,t){ LIAR.room=r; LIAR.token=t; liarSave(); },renderLiar); };
      $('liarGiveUp').onclick=function(){ awayAbandon('liar'); LIAR.token=null; liarSave(); renderLiar(); };
    }
    return;
  }
  p.innerHTML='<div class="composer-status" id="liarStatus" role="status"></div><div id="liarGame"></div>';
  liarFetch();
  LIAR.poll=setInterval(function(){ if(S.view==='liar'&&!document.hidden) liarFetch(); },1000);
}
export { LIAR, liarSave, liarStopPoll, liarFetch, renderLiar };
