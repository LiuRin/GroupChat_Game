/* 农场：状态以服务端为准，写请求保留令牌以便结果未知时对账 */
import { S } from './store.js';
import { $, esc, fmt, restoreFocusAfter } from './core.js';
import { ptsSet } from './room.js';
import { confirmAction } from './ui.js';
import { gjson } from './http.js';

var F={state:null, tab:'plots', busy:false, pending:null, error:'', result:'', timer:null,
  lastFetch:0, offset:0, serial:0, epoch:0, identity:'', offline:false};
var KEY='gq-farm-pending:';
function identity(){ return S.PASS&&S.PASS.id ? S.PASS.id+'|'+S.PASS.sig : ''; }
function restorePending(){
  try{ var p=JSON.parse(sessionStorage.getItem(KEY+(S.PASS&&S.PASS.id||''))||'null'); F.pending=p&&S.PASS&&p.pid===S.PASS.id?p:null; if(F.pending) F.pending.uncertain=true; }
  catch(e){ F.pending=null; }
}
function savePending(pid){
  try{ if(F.pending) sessionStorage.setItem(KEY+F.pending.pid,JSON.stringify(F.pending)); else sessionStorage.removeItem(KEY+pid); }catch(e){}
}
function syncIdentity(){
  var id=identity();
  if(id!==F.identity){ F.identity=id; F.state=null; F.error=''; F.result=''; F.serial++; F.epoch++; restorePending(); }
  return id;
}
function now(){ return Date.now()/1000+F.offset; }
function remaining(t){
  var n=Math.max(0,Math.ceil(t-now())), h=Math.floor(n/3600), m=Math.floor(n%3600/60), s=n%60;
  return h+'时'+String(m).padStart(2,'0')+'分'+String(s).padStart(2,'0')+'秒';
}
function acceptState(state){
  F.state=state; F.offset=state.ServerNow-Date.now()/1000;
  if(typeof state.Points==='number') ptsSet(state.Points);
}
export function farmStart(){
  syncIdentity(); render(); farmRefresh();
  clearInterval(F.timer); F.timer=setInterval(tick,1000);
}
export function farmStop(){ clearInterval(F.timer); F.timer=null; F.serial++; }
export function farmRefresh(){
  var id=syncIdentity(), seq=++F.serial, p=S.PASS;
  var q=p&&p.id?'?pass='+encodeURIComponent(p.id)+'&sig='+encodeURIComponent(p.sig):'';
  F.lastFetch=Date.now();
  return fetch('/api/farm/state'+q).then(function(r){return gjson(r).then(function(d){return {ok:r.ok,d:d};});})
    .then(function(x){
      if(seq!==F.serial||id!==identity()||S.view!=='farm') return;
      if(!x.ok){ F.offline=true; F.state=null; F.error=x.d.error||'农场暂时无法查看，请稍后刷新'; render(); return; }
      if(F.offline) F.error='';
      F.offline=false; acceptState(x.d.State); render();
    }).catch(function(){ if(seq===F.serial&&id===identity()&&S.view==='farm'){ F.offline=true; F.error='连接失败，请刷新重试'; render(); } });
}
function tick(){
  if(S.view!=='farm'||document.hidden) return;
  if(identity()!==F.identity){ farmRefresh(); return; }
  var crossed=false;
  document.querySelectorAll('#farmPanel [data-farm-time]').forEach(function(el){
    var t=Number(el.getAttribute('data-farm-time'));
    if(t<=now()) crossed=true; else el.textContent=remaining(t);
  });
  if(!F.busy && ((crossed&&Date.now()-F.lastFetch>3000)||Date.now()-F.lastFetch>60000)) farmRefresh();
}
function targets(plots){return plots.map(function(p){return {Plot:p.Plot,Version:p.Version};});}
function request(action, data){
  if(F.busy||F.pending||F.offline||!F.state||!F.state.RequestId) return;
  F.pending={pid:S.PASS.id,action:action,data:Object.assign({RequestId:F.state.RequestId},data)};
  savePending(); sendPending();
}
function sendPending(){
  if(F.busy||!F.pending||!S.PASS||F.pending.pid!==S.PASS.id) return;
  var id=identity(), pending=F.pending, epoch=F.epoch, wasUncertain=!!pending.uncertain;
  pending.uncertain=true; savePending();
  F.serial++; F.busy=true; F.error=''; F.result=''; render();
  var body=Object.assign({pass:S.PASS.id,sig:S.PASS.sig},pending.data);
  var controller=new AbortController();
  var timeout=setTimeout(function(){controller.abort();},15000);
  fetch('/api/farm/'+pending.action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:controller.signal})
    .then(function(r){return gjson(r).then(function(d){return {status:r.status,ok:r.ok,d:d};});})
    .then(function(x){
      if(id!==identity()||epoch!==F.epoch){ F.busy=false; syncIdentity(); if(S.view==='farm') farmRefresh(); return; }
      F.busy=false;
      if(x.ok){
        F.pending=null; savePending(pending.pid);
        if(x.d.State) acceptState(x.d.State);
        var n=x.d.Gain;
        F.result=pending.action==='plant'?'已种植 '+x.d.Planted.length+' 块地':
          pending.action==='redeem'?'本金已赎回 '+fmt(n)+' 分':
          typeof n==='number'?'操作完成，实际到账 '+fmt(n)+' 分':'操作完成';
        F.error=''; render(); farmRefresh(); return;
      }
      if(x.status>=500){ F.error='结果待确认，连接恢复后请点“确认结果”'; render(); return; }
      if(wasUncertain){ F.error='无法自动确认上次操作结果：'+(x.d.error||'请查看积分和农场记录'); render(); return; }
      F.pending=null; savePending(pending.pid); F.error=x.d.error||'操作未完成，请刷新后重试';
      render(); if(x.status===409||x.status===403) farmRefresh();
    }).catch(function(){
      F.busy=false;
      if(id!==identity()||epoch!==F.epoch){ syncIdentity(); if(S.view==='farm') farmRefresh(); return; }
      F.error='结果待确认，连接恢复后请点“确认结果”'; render();
    }).finally(function(){clearTimeout(timeout);});
}
function plotHtml(p, st){
  var title=p.Crop===null?'空地':esc(p.Emoji||'🌱')+' '+esc(p.Name);
  var detail='', action='';
  if(p.Stage==='empty'){
    detail=st.Shop?'种植需要 '+fmt(st.Shop.Cost)+' 分':'';
    if(st.Mode==='open'&&st.Shop){
      var short=Math.max(0,st.Shop.Cost-st.Points);
      if(short) detail+=' · 还差 '+fmt(short)+' 分，可通过游戏获取';
      action='<button class="btn" id="farmPlot-'+p.Plot+'" data-farm-action="plant" data-index="'+p.Plot+'" '+(short||F.busy||F.pending?'disabled':'')+'>种植</button>';
    }
  } else {
    if(p.Stage==='growing') detail='成熟倒计时 <span data-farm-time="'+p.MatureAt+'">'+remaining(p.MatureAt)+'</span>';
    else if(p.Stage==='mature') detail='已成熟 · 独占剩余 <span data-farm-time="'+p.OwnerUntil+'">'+remaining(p.OwnerUntil)+'</span>';
    else detail='已成熟 · '+(p.Stolen?'已被偷 '+fmt(p.Stolen)+' 名义分':'可被偷');
    detail+='<br>本金 '+fmt(p.Cost)+' · 名义利润 '+fmt(p.Sell-p.Cost-p.Stolen);
    if((p.Stage==='mature'||p.Stage==='stealable')&&st.Mode!=='configError') action='<button class="btn primary" id="farmPlot-'+p.Plot+'" data-farm-action="harvest" data-index="'+p.Plot+'" '+(F.busy||F.pending?'disabled':'')+'>收获</button>';
    else if(st.Mode==='drain') action='<button class="btn" id="farmPlot-'+p.Plot+'" data-farm-action="redeem" data-index="'+p.Plot+'" '+(F.busy||F.pending?'disabled':'')+'>提前赎回</button>';
  }
  return '<article class="farm-plot"><strong>'+title+'</strong><p>'+detail+'</p>'+action+'</article>';
}
function boardHtml(st){
  var rows=st.Board||[], my=st.MyRank;
  var all=rows.slice();
  if(my&&!rows.some(function(r){return r.PassId===my.PassId;})) all.push(my);
  return all.length?all.map(function(r){return '<div class="farm-row"><div><b>#'+esc(r.Rank)+' '+esc(r.Name)+'</b><div class="farm-note">收获 '+fmt(r.Harvest)+' 块 · 名义净利 '+fmt(r.Net)+' 分</div></div></div>';}).join(''):'<p class="farm-note">还没有收获记录，来种第一块地吧</p>';
}
function logText(row){
  if(row.Kind==='plant') return '种植 · 本金 '+fmt(row.Cost)+' 分';
  if(row.Kind==='harvest') return '收获 · 本金 '+fmt(row.Cost)+'，名义利润 '+fmt(row.Nominal)+'，实际利润 '+fmt(row.Profit)+' 分';
  if(row.Kind==='redeem') return '赎回 · 返还本金 '+fmt(row.Cost)+' 分';
  if(row.Kind==='steal') return '偷菜 · 名义 '+fmt(row.Nominal)+'，实际到账 '+fmt(row.Gain)+' 分';
  if(row.Kind==='lost') return '被偷 · 名义损失 '+fmt(row.Nominal)+' 分';
  return '农场记录';
}
function render(){
  var panel=$('farmPanel'); if(!panel||S.view!=='farm') return;
  var st=F.state;
  restoreFocusAfter(panel,function(){
    var html='<div class="farm-head"><h2>偷菜农场</h2><button class="btn" id="farmRefresh">刷新</button></div>';
    if(F.error) html+='<div class="farm-error" role="alert">'+esc(F.error)+'</div>';
    if(F.result) html+='<div class="farm-result" role="status">'+esc(F.result)+'</div>';
    if(F.pending) html+='<div class="farm-warning" role="status">上次操作结果待确认，请先确认结果，不会重复执行 <button class="btn" id="farmRetry" '+(F.busy?'disabled':'')+'>'+(F.busy?'确认中…':'确认结果')+'</button> <button class="btn" id="farmDismiss" '+(F.busy?'disabled':'')+'>关闭待确认提示</button></div>';
    if(!st){ panel.innerHTML=html+'<p class="farm-note">'+(F.error?'请刷新重试':'正在查看农场…')+'</p>'; bind(panel); return; }
    if(st.Mode==='configError') html+='<div class="farm-warning">农场配置暂不可用，当前仅供查看，操作恢复后可继续</div>';
    if(!st.Registered){
      html+='<p class="farm-note">注册账号后可以种植、收获和拜访群友的农场</p><button class="btn primary" id="farmRegister">注册或登录</button>';
      panel.innerHTML=html; bind(panel); return;
    }
    if(st.Mode==='drain') html+='<div class="farm-warning">农场正在停止运营：可收获成熟作物，或提前赎回本金；未结算利润不会发放</div>';
    html+='<div class="farm-summary"><span>可用积分 <b>'+fmt(st.Points)+'</b></span><span>地块本金 <b>'+fmt(st.Locked)+'</b></span>';
    if(st.Today) html+='<span>今日剩余偷菜 <b>'+fmt(st.Today.RemainingCount)+'</b> 次 / <b>'+fmt(st.Today.RemainingPoints)+'</b> 名义分</span>';
    html+='</div><div class="farm-tabs" role="tablist" aria-label="农场页面">';
    [['plots','我的农场'],['neighbors','去偷菜'],['log','记录'],['board','农场榜']].forEach(function(t){
      html+='<button class="btn farm-tab" role="tab" id="farmTab-'+t[0]+'" data-farm-tab="'+t[0]+'" aria-controls="farmTabPanel" aria-selected="'+(F.tab===t[0])+'" tabindex="'+(F.tab===t[0]?'0':'-1')+'">'+t[1]+'</button>';
    });
    html+='</div><div role="tabpanel" id="farmTabPanel" aria-labelledby="farmTab-'+F.tab+'">';
    if(F.tab==='plots'){
      var plots=st.Plots||[], empty=plots.filter(function(p){return p.Stage==='empty';}), mature=plots.filter(function(p){return p.Stage==='mature'||p.Stage==='stealable';});
      if(st.Shop) html+='<p class="farm-note">'+esc(st.Shop.Name)+' · 种植 '+fmt(st.Shop.Cost)+' 分，收获时返还本金；利润经过收益曲线，实际到账以结算为准</p>';
      if(st.Mode==='open'||st.Mode==='drain') html+='<div class="farm-actions">'+(st.Mode==='open'?'<button class="btn" id="farmPlantAll" data-farm-action="plant-all" '+(!empty.length||F.busy||F.pending?'disabled':'')+'>一键种植</button>':'')+'<button class="btn primary" id="farmHarvestAll" data-farm-action="harvest-all" '+(!mature.length||F.busy||F.pending?'disabled':'')+'>一键收获</button></div>';
      if(st.Mode==='open'&&st.Shop&&empty.length&&st.Points<st.Shop.Cost) html+='<p class="farm-note">积分不够种地，还差 '+fmt(st.Shop.Cost-st.Points)+' 分 <button class="btn" id="farmEarnPoints" data-go="home">去首页玩游戏赚积分</button></p>';
      html+='<div class="farm-grid">'+plots.map(function(p){return plotHtml(p,st);}).join('')+'</div>';
    } else if(F.tab==='neighbors'){
      var ns=st.Neighbors||[];
      if(st.Today&&(st.Today.RemainingCount<=0||st.Today.RemainingPoints<=0)) html+='<p class="farm-note">今日偷菜额度已用完，明天再来</p>';
      if(!ns.length) html+='<p class="farm-note">目前没有可偷的成熟作物，稍后再来看看</p>';
      ns.forEach(function(n){ html+='<div class="farm-row"><div><b>'+esc(n.Name)+'</b><div class="farm-note">'+n.Plots.length+' 块可偷地</div></div><div>'+n.Plots.map(function(p){return '<button class="btn" id="farmSteal-'+esc(n.PassId)+'-'+p.Plot+'" data-farm-steal="'+esc(n.PassId)+'" data-index="'+p.Plot+'" data-version="'+p.Version+'" '+(st.Mode!=='open'||!p.Amount||F.busy||F.pending?'disabled':'')+'>'+esc(p.Emoji)+' 偷 '+fmt(p.Amount)+' 名义分</button>';}).join(' ')+'</div></div>'; });
    } else if(F.tab==='log'){
      var log=st.Log||[];
      html+=log.length?log.map(function(row){return '<div class="farm-row"><div>'+esc(logText(row))+'<div class="farm-note">'+esc(new Date(row.Time*1000).toLocaleString())+'</div></div></div>';}).join(''):'<p class="farm-note">还没有农场记录，种下一块地吧</p>';
    } else html+=boardHtml(st);
    html+='</div>'; panel.innerHTML=html; bind(panel);
  });
}
function bind(panel){
  var refresh=$('farmRefresh'); if(refresh) refresh.onclick=function(){F.error='';farmRefresh();};
  if(F.offline) panel.querySelectorAll('[data-farm-action],[data-farm-steal]').forEach(function(b){b.disabled=true;});
  var retry=$('farmRetry'); if(retry) retry.onclick=sendPending;
  var dismiss=$('farmDismiss'); if(dismiss) dismiss.onclick=function(){
    var pending=F.pending, id=identity();
    confirmAction({title:'关闭待确认提示？',body:'关闭后无法再通过此提示确认上次操作结果，操作可能已经完成。请先查看积分和农场记录',danger:true,okText:'关闭提示',cancelText:'继续确认',onConfirm:function(){
      if(identity()!==id||F.pending!==pending||F.busy) return;
      F.pending=null; savePending(pending.pid); F.error=''; render(); farmRefresh();
    }});
  };
  var reg=$('farmRegister'); if(reg) reg.onclick=function(){
    if(typeof window.GQ_REG_GATE==='function') window.GQ_REG_GATE('注册后可以经营农场').then(function(){syncIdentity();farmRefresh();}).catch(function(){ F.error='完成注册或登录后再试'; render(); });
    else {F.error='请通过右上角头像注册或登录';render();}
  };
  panel.querySelectorAll('[data-farm-tab]').forEach(function(b){
    b.onclick=function(){F.tab=b.dataset.farmTab;render();};
    b.onkeydown=function(e){
      if(e.key!=='ArrowRight'&&e.key!=='ArrowLeft'&&e.key!=='Home'&&e.key!=='End') return;
      e.preventDefault(); var tabs=['plots','neighbors','log','board'], i=tabs.indexOf(b.dataset.farmTab);
      i=e.key==='Home'?0:e.key==='End'?tabs.length-1:(i+(e.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;
      F.tab=tabs[i]; render(); $('farmTab-'+F.tab).focus();
    };
  });
  panel.querySelectorAll('[data-farm-action]').forEach(function(b){ b.onclick=function(){
    var action=b.dataset.farmAction, plots=F.state.Plots, selected;
    if(action==='plant-all') selected=plots.filter(function(p){return p.Stage==='empty';});
    else if(action==='harvest-all') selected=plots.filter(function(p){return p.Stage==='mature'||p.Stage==='stealable';});
    else selected=plots.filter(function(p){return p.Plot===Number(b.dataset.index);});
    var kind=action.replace('-all',''), data={Targets:targets(selected)};
    if(kind==='redeem'){
      confirmAction({title:'提前赎回这块地？',body:'只返还本金 '+fmt(selected[0].Cost)+' 分，不发放尚未结算的利润，赎回后不能恢复',danger:true,okText:'赎回本金',cancelText:'取消',onConfirm:function(){request(kind,data);}});
    } else request(kind,data);
  }; });
  panel.querySelectorAll('[data-farm-steal]').forEach(function(b){b.onclick=function(){request('steal',{Target:b.dataset.farmSteal,Plot:Number(b.dataset.index),Version:Number(b.dataset.version)});};});
}
