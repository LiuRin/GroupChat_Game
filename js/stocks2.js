/* stocks2.js — 模拟炒股2 完整版前端（多因子行情 + 订单簿撮合 + T+1 + 独立模拟点）
 * 依赖：core.js($,esc)、store.js(S)、room.js(roomStatus)、http.js(apiPost)
 * 约定：① 模拟点独立记账（每人初始 10 万模拟点，与站内积分互不关联）
 * ② 价格 1s 一跳（等值推进），本视图 2s 轮询拉快照，指纹跳过无变化重绘
 * ③ ECharts 按需加载（v1 同款），降级 SVG  */
import { $, esc } from './core.js';
import { S } from './store.js';
import { roomStatus } from './room.js';
import { apiPost } from './http.js';

var SK2={view:null,poll:null,key:'',busy:false,sel:'ALHS',qty:100,tab:'daily',
         chart:null,ech:null,mountToken:0,tabL:'all'};
var SK_UP='#F0736F', SK_DN='#3FBF7F';

function stocks2StopPoll(){ if(SK2.poll){ clearInterval(SK2.poll); SK2.poll=null; } }
function stocks2Auth(){
  return (S.PASS&&S.PASS.id&&S.PASS.sig)
    ?('?pass='+encodeURIComponent(S.PASS.id)+'&sig='+encodeURIComponent(S.PASS.sig)+'&sid='+encodeURIComponent(SK2.sel))
    :('?sid='+encodeURIComponent(SK2.sel));
}
function stocks2Fetch(){
  fetch('/api/stocks2/state'+stocks2Auth())
    .then(function(r){ return r.json(); })
    .then(function(d){ if(d&&d.ok&&d.state) stocks2Apply(d.state); })
    .catch(function(e){ console.error('stocks2 fetch fail:', e); roomStatus('stocks2Status','行情拉取失败，稍后自动重试',true); });
}
function stocks2StartPoll(){
  stocks2StopPoll();
  SK2.poll=setInterval(function(){
    if(S.view!=='stocks2'||document.hidden) return;
    stocks2Fetch();
  },2000);
}
function stocks2Apply(st){
  SK2.view=st;
  var key=JSON.stringify([st.day,st.tick,st.index,
    st.market.map(function(m){ return [m.sid,m.price,m.chg,m.halted]; }),
    st.me,st.myOrdersAll,st.dragon,st.announcements.length]);
  var fresh=(key!==SK2.key);
  SK2.key=key;
  if(!fresh){
    /* 指纹未变也顺路清掉上次的报错文案（首次预生成行情时 fetch 可能失败过一次） */
    var se=document.getElementById('stocks2Status');
    if(se&&se.textContent) se.innerHTML='';
    return;
  }
  var se2=document.getElementById('stocks2Status');
  if(se2&&se2.textContent) se2.innerHTML='';
  stocks2Render();
  sk2DrawChart();
  sk2DrawPnl();
}

function fmt(n){ return n==null?'—':Number(n).toFixed(2); }
function sk2ChgCls(v){ return v>0?' up':(v<0?' dn':' flat'); }
function sk2Pct(v){ return (v>0?'+':'')+v.toFixed(2)+'%'; }
function sk2Stock(sid){ var st=SK2.view; return st?st.market.find(function(x){ return x.sid===sid; }):null; }

/* ── 渲染 ─────────────────────────────────────────────────────────── */
function stocks2Render(){
  var st=SK2.view, p=$('stocks2Panel');
  if(!st||!p) return;
  if(SK2.chart){ try{ SK2.chart.dispose(); }catch(e){} SK2.chart=null; }
  SK2.mountToken++;
  var host=$('stocks2Game');
  if(!host){ p.innerHTML='<div id="stocks2Status" class="composer-status"></div><div id="stocks2Game"></div>'; }
  var me=st.me, authed=!!st.me;
  var m=sk2Stock(SK2.sel)||st.market[0];

  var html='<div class="section-title">模拟炒股2 · 群友纸上交易所</div>'
    /* 顶栏 */
    +'<div class="sk2-topbar">'
    +'<span class="sk2-topi">模拟大盘 <b class="num">'+Number(st.index).toFixed(2)+'</b> <span class="num '+sk2ChgCls(st.indexChg)+'">'+sk2Pct(st.indexChg)+'</span></span>'
    +'<span class="sk2-topi">涨跌家数 <b class="up">'+st.up+'</b>/<b class="flat">'+st.flat+'</b>/<b class="dn">'+st.down+'</b></span>'
    +(authed?'<span class="sk2-topi">现金 <b class="num">'+fmt(me.cash)+'</b> · 总资产 <b class="num">'+fmt(me.total)+'</b></span>':'<span class="hint">游客只读 · 登录后自动获得 10 万模拟点</span>')
    +'<span class="sk2-topi text-xs">第 '+st.day+' 交易日 · tick '+st.tick+'/240</span>'
    +(authed?'<button class="sk2-mini" data-sk2act="reset">重置账户</button>':'')+'</div>'
    +'<div class="sk2-annbar hint" style="display:block">'+esc((st.announcements&&st.announcements[0]||{}).text||'暂无公告')+'</div>'
    /* 三栏主体 */
    +'<div class="sk2-layout">'
    /* 左栏 */
    +'<div class="sk2-col-l">'
    +'<input id="sk2Search" class="sk2-input" placeholder="搜索：名称">'
    +'<div class="sk2-tabs">'
    +'<button class="sk2-tab'+(SK2.tabL==='all'?' sel':'')+'" data-tabl="all">全部</button>'
    +'<button class="sk2-tab'+(SK2.tabL==='fav'?' sel':'')+'" data-tabl="fav">自选股</button>'
    +'<button class="sk2-tab'+(SK2.tabL==='sector'?' sel':'')+'" data-tabl="sector">板块热度</button>'
    +'<button class="sk2-tab'+(SK2.tabL==='dragon'?' sel':'')+'" data-tabl="dragon">龙虎榜</button></div>'
    +'<div id="sk2Left" class="sk2-list"></div>'
    +'<div class="sk2-k">板块热度榜</div><div id="sk2Sector" class="sk2-list"></div>'
    +'<div class="sk2-k">简易龙虎榜（当日成交额 Top5）</div><div id="sk2Dragon" class="sk2-list"></div>'
    +'</div>'
    /* 中栏 */
    +'<div class="sk2-col-m">'
    +'<div id="sk2HeadBox"></div>'
    +'<div class="sk2-charttabs">'
    +'<button class="sk2-tabbtn'+(SK2.tab==='minute'?' on':'')+'" data-charttab="minute">分时</button>'
    +'<button class="sk2-tabbtn'+(SK2.tab==='daily'?' on':'')+'" data-charttab="daily">日K · MA</button></div>'
    +'<div id="sk2Chart" style="height:280px"></div>'
    +'<div class="sk2-k">五档盘口（做市商报价 + 群友挂单排队 + 涨跌停封单）</div>'
    +'<div id="sk2Book" class="sk2-book"></div>'
    +'</div>'
    /* 右栏 */
    +'<div class="sk2-col-r">'
    +(authed
      ?'<div class="sk2-panel"><div class="sk2-k">限价委托（T+1 · 整手 '+st.unit+' 股 · ±'+Math.round(st.priceLimit*100)+'%）</div>'
        +'<div class="sk2-form"><label>限价<input id="sk2Price" type="number" step="0.01" value="'+fmt(m?m.price:0)+'"></label>'
        +'<label>数量<input id="sk2Qty" type="number" step="'+st.unit+'" value="'+SK2.qty+'"></label></div>'
        +'<div id="sk2OrdHint" class="sk2-hint">—</div>'
        +'<div class="sk2-btns"><button class="btn primary" data-sk2act="buy">买入</button>'
        +'<button class="btn" data-sk2act="sell">卖出</button></div>'
        +'<div id="sk2TradeMsg" class="sk2-msg"></div></div>'
      :'<div class="sk2-panel"><div class="sk2-k">游客只读</div><div class="hint">登录通行证后自动获得 10 万模拟点。</div>'
        +'<div class="sk2-btns"><a class="btn primary" data-go="home">去主站登录 →</a></div></div>')
    +'<div class="sk2-panel"><div class="sk2-k">今日委托队列 <button class="sk2-mini" data-sk2act="cancelall">全撤</button></div><div id="sk2Orders"></div></div>'
    +'<div class="sk2-panel"><div class="sk2-k">持仓面板（浮盈亏随行情跳动）</div><div id="sk2Holdings"></div></div>'
    +'<div class="sk2-panel"><div class="sk2-k">今日成交</div><div id="sk2Trades"></div></div>'
    +'</div></div>'
    /* 底部 */
    +'<div class="sk2-bottom2">'
    +'<div class="sk2-panel"><div class="sk2-k">完整交割单</div><div id="sk2Deals"></div></div>'
    +'<div class="sk2-panel"><div class="sk2-k">盈亏统计（每日收盘总资产曲线）</div><div id="sk2PnlChart" style="height:170px"></div>'
    +'<div id="sk2PnlStat" class="sk2-stat"></div></div></div>'
    +'<div class="sk2-panel sk2-annlist"><div class="sk2-k">公告推送（全群同步）</div><div id="sk2Anns"></div></div>'
    +sk2Learn();
  host.innerHTML=html;
  stocks2Bind(st);
  sk2RenderAll();
  var tm=$('sk2TradeMsg');
  if(tm&&SK2.tradeMsg) tm.innerHTML=SK2.tradeMsg;   /* 轮询重绘后回填委托提示 */
  sk2DrawChart();
  sk2DrawPnl();
}

function sk2Learn(){
  var cards=[
    ['复利与 72 法则','年化 8% → 72/8 = 9 年翻一倍；年化 18% 的信用卡债约 4 年翻倍。','别用算术平均看收益：+50% 再 −50% 实际亏 25%。'],
    ['价格是供需碰出来的','台风减产→供给左移→涨价。供给固定的门票只能靠价格出清。','「需求量变化」≠「需求变化」。'],
    ['短期涨跌≈随机游走','本模拟器价格 = 漂移 + 波动。短期方向是噪音，长期才看漂移与价值回归。','高位的股票波动更剧烈——泡沫越大越癫。'],
    ['K 线与均线','一根 K 线记开高低收；MA5 上穿 MA20 称金叉。','技术指标是概率暗示不是水晶球。'],
    ['PE：几年回本','市盈率 = 股价÷每股收益，必须配增长读；跨行业比 PE 是新手第一坑。','周期股利润顶点时 PE 最低，但盈利马上要崩。'],
    ['损失厌恶与处置效应','亏 100 的痛 ≈ 赚 100 的爽的 2 倍（卡尼曼）。人们砍掉冠军、死扛垃圾。','对策：买入前写好卖出纪律，少看盘。'],
  ];
  return '<details class="sk2-learn"><summary>📘 学点金融再下单（浓缩卡）</summary><div class="sk2-cards">'
    +cards.map(function(c){ return '<div class="sk2-card"><b>'+esc(c[0])+'</b><p>'+esc(c[1])+'</p><p class="sk2-warn">⚠ '+esc(c[2])+'</p></div>'; }).join('')
    +'</div><div class="sk2-links">延伸阅读：<a href="https://openstax.org/details/books/principles-economics-3e" target="_blank">OpenStax 经济学原理</a> · '
    +'<a href="https://openstax.org/details/books/principles-finance" target="_blank">OpenStax 金融学原理</a> · '
    +'<a href="https://www.investopedia.com" target="_blank">Investopedia</a></div>'
    +'<div class="hint" style="display:block;margin-top:6px">模拟参数为教学设定（波动高于真实市场）；模拟点独立于站内积分；不构成投资建议。</div></details>';
}

function sk2RenderAll(){
  var st=SK2.view; if(!st) return;
  sk2RenderTop(); sk2RenderLeft(); sk2RenderHead(); sk2RenderBook(); sk2RenderPanels(); sk2RenderAnns();
}
function sk2RenderTop(){
  var st=SK2.view, me=st.me;
  var el=$('sk2Idx'); if(el){ el.textContent=Number(st.index).toFixed(2); el.className='num '+sk2ChgCls(st.indexChg); }
  var ic=$('sk2IdxChg'); if(ic){ ic.textContent=sk2Pct(st.indexChg); ic.className='num '+sk2ChgCls(st.indexChg); }
  var ad=$('sk2Adv'); if(ad) ad.innerHTML='<b class="up">'+st.up+'</b>/<b class="flat">'+st.flat+'</b>/<b class="dn">'+st.down+'</b>';
  var c=$('sk2Cash'); if(c&&me) c.textContent=fmt(me.cash);
  var t=$('sk2Total'); if(t&&me) t.textContent=fmt(me.total);
  var d=$('sk2Day'); if(d) d.textContent='第 '+st.day+' 交易日 · tick '+st.tick+'/240';
  var ab=$('sk2AnnBar'); if(ab) ab.textContent=(st.announcements&&st.announcements[0]||{}).text||'暂无公告';
}
function sk2RenderLeft(){
  var st=SK2.view, el=$('sk2Left'); if(!el) return;
  var q=($('sk2Search')||{}).value||'';
  var favSet={}; ((st.me&&st.me.favorites)||[]).forEach(function(x){ favSet[x]=1; });
  if(SK2.tabL==='sector'){
    el.innerHTML=st.sectorHeat.map(function(x){ return '<div class="sk2-row"><span>'+esc(x.name)+'</span><span class="num '+sk2ChgCls(x.avg)+'">'+sk2Pct(x.avg)+'</span></div>'; }).join('');
    return;
  }
  if(SK2.tabL==='dragon'){
    var rows=(st.dragon&&st.dragon.rows)||[];
    el.innerHTML=rows.length?rows.map(function(r,i){ return '<div class="sk2-row"><span>'+(i+1)+'. '+esc(r.name)+'</span><span class="num">'+Number(r.amount).toLocaleString()+'</span></div>'; }).join('')
      :'<div class="hint">当日还没有成交</div>';
    return;
  }
  var ql=q.toLowerCase();
  var rows=st.market.filter(function(x){
    return (SK2.tabL==='all'||favSet[x.sid])&&(!ql||x.name.toLowerCase().includes(ql)); });
  if(!rows.length) rows=st.market;
  el.innerHTML=rows.map(function(x){
    var star=favSet[x.sid]?' ★':'';
    return '<div class="sk2-row cursor'+(x.sid===SK2.sel?' sel':'')+'" data-pick="'+x.sid+'">'
      +'<span>'+esc(x.name)+star
      +(x.halted?'<span class="text-xs up ml-1">停</span>':'')+'</span>'
      +'<span class="num">'+fmt(x.price)+' <span class="text-xs '+sk2ChgCls(x.chg)+'">'+sk2Pct(x.chg)+'</span></span></div>'; }).join('');
  Array.prototype.forEach.call(el.querySelectorAll('[data-pick]'),function(e){
    e.onclick=function(){ SK2.sel=e.getAttribute('data-pick'); SK2.key=''; stocks2Render(); sk2DrawChart(); };
  });
  var sh=$('sk2Sector');
  if(sh) sh.innerHTML=st.sectorHeat.map(function(x){
    return '<div class="sk2-row"><span>'+esc(x.name)+'</span><span class="num '+sk2ChgCls(x.avg)+'">'+sk2Pct(x.avg)+'</span></div>'; }).join('');
  var dg=$('sk2Dragon');
  if(dg){
    var rows=(st.dragon&&st.dragon.rows)||[];
    dg.innerHTML=rows.length?rows.map(function(r,i){
      return '<div class="sk2-row"><span>'+(i+1)+'. '+esc(r.name)+'</span><span class="num">'+Number(r.amount).toLocaleString()+'</span></div>'; }).join('')
      :'<div class="hint">当日还没有成交</div>';
  }
}
function sk2RenderHead(){
  var st=SK2.view, t=sk2Stock(SK2.sel); if(!t) return;
  var head=$('sk2HeadBox'); if(!head) return;
  var favs=(st.me&&st.me.favorites)||[];
  head.innerHTML='<div class="sk2-stockhead"><b>'+esc(t.name)+'</b>'
    +'<b class="num sk2-price '+sk2ChgCls(t.chg)+'">'+fmt(t.price)+'</b>'
    +'<span class="num '+sk2ChgCls(t.chg)+'">'+sk2Pct(t.chg)+'</span>'
    +(t.halted?'<span class="sk2-halt">停牌</span>':'')
    +'<span class="hint">涨停 '+fmt(t.upLimit)+' · 跌停 '+fmt(t.dnLimit)+' · 今开 '+(t.open==null?'—':fmt(t.open))+' · 最高 '+fmt(t.high)+' · 最低 '+fmt(t.low)+' · 换手 '+fmt(t.turnover)+'% · 量比 '+fmt(t.volRatio)+'</span>'
    +(st.me?'<button class="sk2-mini" data-sk2act="fav">'+(favs.includes(SK2.sel)?'★ 已自选':'★ 加自选')+'</button>':'')+'</div>';
}
function sk2RenderBook(){
  var st=SK2.view; if(!st||!st.sel||!st.sel.book) return;
  var q=st.sel.book, qu=st.sel.queue||{bids:{},asks:{}};
  var el=$('sk2Book'); if(!el) return;
  var row=function(label,p,v,pq){
    return '<div class="flex justify-between"><span class="text-slate-500">'+label+'</span><span class="num">'+p.toFixed(2)+'</span><span class="num '+(pq?'text-amber-400':'')+'">'+v+(pq?'+'+pq:'')+'</span></div>'; };
  var asks='',bids='';
  for(var i=4;i>=0;i--){
    var a=q.asks[i];
    asks+=a?row('卖'+(i+1),a.price,a.qty,qu.asks[a.price]||0)
      :'<div class="flex justify-between text-slate-600"><span>卖'+(i+1)+'</span><span class="seal">涨停封单</span><span></span></div>';
  }
  for(var j=0;j<5;j++){
    var b=q.bids[j];
    bids+=b?row('买'+(j+1),b.price,b.qty,qu.bids[b.price]||0)
      :'<div class="flex justify-between text-slate-600"><span>买'+(j+1)+'</span><span class="seal">跌停封单</span><span></span></div>';
  }
  el.innerHTML='<div class="text-xs '+(q.at_up?'up':(q.at_dn?'dn':'text-slate-500'))+'">'
    +(q.at_up?'涨停封板：买单排队难成交':(q.at_dn?'跌停封板：卖单排队难成交':('做市商库存偏移 '+((q.inv||0)*100).toFixed(2)+'%')))+'</div>'
    +'<div class="grid grid-cols-2 gap-4"><div>'+asks+'</div><div>'+bids+'</div></div>';
}
function sk2RenderPanels(){
  var st=SK2.view, me=st.me;
  var el=$('sk2Orders');
  if(el){
    var live=st.myOrders||[];
    el.innerHTML=live.length?live.map(function(o){
      return '<div class="sk2-row"><span>'+(o.side==='buy'?'<span class="up">买</span>':'<span class="dn">卖</span>')+' '+esc(o.name)+' '+fmt(o.price)+'×'+(o.qty-o.filled)+'/'+o.qty
        +(o.status==='部成'?' <span class="text-xs text-amber-400">部成</span>':'')+'</span>'
        +'<button class="sk2-mini" data-cancel="'+o.oid+'">撤</button></div>'; }).join('')
      :'<div class="hint">无在途委托</div>';
    Array.prototype.forEach.call(el.querySelectorAll('[data-cancel]'),function(b){
      b.onclick=function(){
        apiPost('/api/stocks2/cancel',{pass:S.PASS.id,sig:S.PASS.sig,oid:b.getAttribute('data-cancel')})
          .then(function(r){ return r.json(); })
          .then(function(d){ toast2(d.ok?'已撤单':(d.error||'撤单失败'),!d.ok); stocks2Fetch(); });
      };
    });
  }
  var hl=$('sk2Holdings');
  if(hl){
    var hs=me?me.holdings:[];
    hl.innerHTML=hs.length?hs.map(function(h){
      return '<div class="sk2-row cursor" data-hold="'+h.sid+'"><span>'+esc(h.name)+' '+h.qty+'股'
        +(h.avail<h.qty?' <span class="text-xs text-amber-400">可卖'+h.avail+'</span>':'')+'</span>'
        +'<span class="num">'+fmt(h.price)+' <span class="text-xs '+sk2ChgCls(h.pl)+'">'+(h.pl>0?'+':'')+fmt(h.pl)+'</span></span></div>'; }).join('')
      :'<div class="hint">空仓</div>';
    Array.prototype.forEach.call(hl.querySelectorAll('[data-hold]'),function(e){
      e.onclick=function(){ SK2.sel=e.dataset.hold; sk2RenderAll(); sk2DrawChart(); };
    });
  }
  var td=$('sk2Trades');
  if(td){
    var ts=me?(me.trades||[]).filter(function(t){ return t.day===st.day; }):[];
    td.innerHTML=ts.length?ts.map(function(t){
      return '<div class="sk2-row"><span>'+(t.side==='buy'?'<span class="up">买</span>':'<span class="dn">卖</span>')+' '+esc(t.name)+'</span>'
        +'<span class="num text-xs">'+fmt(t.price)+'×'+t.qty+' 费'+fmt(t.commission+t.tax)+'</span></div>'; }).join('')
      :'<div class="hint">今日暂无成交</div>';
  }
  var dl=$('sk2Deals');
  if(dl){
    var all=me?(me.trades||[]):[];
    dl.innerHTML=all.length?'<table class="sk2-table"><tr><th class="text-left">日</th><th>标的</th><th>方向</th><th>价格</th><th>数量</th><th>金额</th><th>佣金</th><th>印花税</th></tr>'
      +all.map(function(t){
        return '<tr><td class="text-left">D'+t.day+'</td><td class="text-center">'+esc(t.name)+'</td>'
          +'<td class="text-center '+(t.side==='buy'?'up':'dn')+'">'+(t.side==='buy'?'买入':'卖出')+'</td>'
          +'<td class="num text-right">'+fmt(t.price)+'</td><td class="num text-right">'+t.qty+'</td>'
          +'<td class="num text-right">'+fmt(t.amount)+'</td><td class="num text-right">'+fmt(t.commission)+'</td>'
          +'<td class="num text-right">'+fmt(t.tax)+'</td></tr>'; }).join('')+'</table>'
      :'<div class="hint">还没有交割记录</div>';
  }
  var pn=$('sk2PnlStat');
  if(pn&&me){
    pn.innerHTML='总资产 <b class="num">'+fmt(me.total)+'</b> · 总收益率 <b class="num '+sk2ChgCls(me.ret)+'">'+sk2Pct(me.ret)
      +'</b> · 已实现 <b class="num '+sk2ChgCls(me.realized)+'">'+(me.realized>0?'+':'')+fmt(me.realized)+'</b> · 累计费用 <b class="num">'+fmt(me.fees)+'</b>';
  }
  var oh=$('sk2OrdHint');
  if(oh&&me){
    var t=sk2Stock(SK2.sel);
    var pos=me.holdings.find(function(h){ return h.sid===SK2.sel; });
    oh.innerHTML=t?('涨停 '+fmt(t.upLimit)+' / 跌停 '+fmt(t.dnLimit)+' · 可用 '+fmt(me.availCash)
      +(pos?' · 可卖 '+pos.avail+' 股（T+1）':' · 未持仓')):'—';
  }
  var an=$('sk2Anns');
  if(an) an.innerHTML=(st.announcements||[]).map(function(a){
    return '<div class="sk2-annrow"><span class="text-slate-500">D'+a.day+'</span> '+esc(a.text)+'</div>'; }).join('')
    ||'<div class="hint">暂无公告</div>';
  var hd=$('sk2HeadBox');
  if(hd){
    var t2=sk2Stock(SK2.sel);
    if(t2){
      var favs=(me&&me.favorites)||[];
      hd.innerHTML='<div class="sk2-stockhead"><b>'+esc(t2.name)+'</b>'
        +'<b class="num sk2-price '+sk2ChgCls(t2.chg)+'">'+fmt(t2.price)+'</b>'
        +'<span class="num '+sk2ChgCls(t2.chg)+'">'+sk2Pct(t2.chg)+'</span>'
        +(t2.halted?'<span class="sk2-halt">停牌</span>':'')
        +'<span class="hint">涨停 '+fmt(t2.upLimit)+' · 跌停 '+fmt(t2.dnLimit)+' · 今开 '+(t2.open==null?'—':fmt(t2.open))+' · 最高 '+fmt(t2.high)+' · 最低 '+fmt(t2.low)+' · 换手 '+fmt(t2.turnover)+'% · 量比 '+fmt(t2.volRatio)+'</span>'
        +(st.me?'<button class="sk2-mini" data-sk2act="fav">'+(favs.includes(SK2.sel)?'★ 已自选':'★ 加自选')+'</button>':'')+'</div>';
    }
  }
}
function sk2RenderAnns(){
  var st=SK2.view, an=$('sk2Anns');
  if(an) an.innerHTML=(st.announcements||[]).map(function(a){
    return '<div class="sk2-annrow"><span class="text-slate-500">D'+a.day+'</span> '+esc(a.text)+'</div>'; }).join('')
    ||'<div class="hint">暂无公告</div>';
}

/* ── 图表（echarts）───────────────────────────────────────────────── */
function sk2EnsureEcharts(){
  if(window.echarts) return Promise.resolve(true);
  if(SK2.ech) return SK2.ech;
  SK2.ech=new Promise(function(res){
    var s=document.createElement('script');
    s.src='/vendor/echarts.min.js';
    s.onload=function(){ res(!!window.echarts); };
    s.onerror=function(){ SK2.ech=null; res(false); };
    document.head.appendChild(s);
  });
  return SK2.ech;
}
function sk2Mount(option){
  var tok=SK2.mountToken;
  sk2EnsureEcharts().then(function(ok){
    if(tok!==SK2.mountToken||!$('sk2Chart')) return;
    var box=$('sk2Chart');
    if(!ok){ box.innerHTML='<div class="hint" style="text-align:center;padding-top:60px">图表库加载失败</div>'; return; }
    if(SK2.chart){ try{ SK2.chart.dispose(); }catch(e){} SK2.chart=null; }
    SK2.chart=echarts.init(box,null,{renderer:'canvas'});
    SK2.chart.setOption(option);
  }).catch(function(){});
}
window.addEventListener('resize',function(){
  if(SK2.chart){ try{ SK2.chart.resize(); }catch(e){} }
  if(SK2.pnlChart){ try{ SK2.pnlChart.resize(); }catch(e){} }
});
function sk2DrawChart(){
  if(!SK2.view||!$('sk2Chart')) return;
  if(SK2.tab==='minute') sk2DrawMinute(); else sk2DrawDaily();
}
function sk2DrawMinute(){
  var st=SK2.view; if(!st||!st.sel) return;
  var sel=st.sel, ticks=(sel.ticks||[]).filter(function(t){ return !t.halt; });
  if(ticks.length<2) return;
  var prevClose=(st.market.find(function(x){ return x.sid===sel.sid; })||{}).prevClose||0;
  var labels=ticks.map(function(t){ return String(Math.floor(t.b/60)).padStart(2,'0')+':'+String(t.b%60).padStart(2,'0'); });
  var dotColor=ticks.map(function(t,i){ return (i===0?t.p>=prevClose:t.p>=ticks[i-1].p)?'#ef4444':'#22c55e'; });
  var sp=0,sv=0; var avg=ticks.map(function(t,i){ sp+=t.p*t.v; sv+=t.v; return sv?+(sp/sv).toFixed(3):t.p; });
  sk2Mount({
    animation:false, backgroundColor:'transparent', textStyle:{color:'#9AA7B8',fontSize:11},
    grid:{left:6,right:52,top:26,bottom:30,containLabel:true},
    legend:{data:['价格','均价'],textStyle:{color:'#9AA7B8',fontSize:11},top:2},
    tooltip:{trigger:'axis',confine:true,textStyle:{color:'#E6ECF5',fontSize:12},
      backgroundColor:'#141821',borderColor:'rgba(255,255,255,.16)',borderWidth:1},
    xAxis:{type:'category',data:labels,axisLabel:{color:'#7E93AA',fontSize:10,hideOverlap:true},
      axisLine:{lineStyle:{color:'rgba(255,255,255,.14)'}}},
    yAxis:{scale:true,position:'right',axisLabel:{color:'#7E93AA',fontSize:10},
      splitLine:{lineStyle:{color:'rgba(255,255,255,.06)'}}},
    series:[
      {name:'价格',type:'line',data:ticks.map(function(t){ return t.p;}),
        showSymbol:true,symbol:'rect',symbolSize:5,
        itemStyle:{color:function(p){ return dotColor[p.dataIndex]; }},
        lineStyle:{color:prevClose<=(ticks[0]?ticks[0].p:0)?SK_UP:SK_DN,width:1.4},z:3},
      {name:'均价',type:'line',data:avg,showSymbol:false,
        lineStyle:{color:'#fbbf24',width:1,type:'dashed'},z:2},
      {name:'昨收',type:'line',data:labels.map(function(){ return prevClose;}),showSymbol:false,
        lineStyle:{color:'rgba(255,255,255,.25)',width:1,type:'dotted'},z:1},
    ],
  });
}
function sk2DrawDaily(){
  var st=SK2.view; if(!st||!st.sel) return;
  var bars=(st.sel.bars||[]).slice(-90);
  if(bars.length<2) return;
  var labels=bars.map(function(b){ return 'D'+b.d; });
  var ma=function(n){
    return bars.map(function(_,i){
      if(i<n-1) return null;
      var acc=0; for(var j=i-n+1;j<=i;j++) acc+=bars[j].c;
      return +(acc/n).toFixed(3); });
  };
  sk2Mount({
    animation:false, backgroundColor:'transparent', textStyle:{color:'#9AA7B8',fontSize:11},
    grid:{left:6,right:52,top:26,bottom:44,containLabel:true},
    legend:{data:['日K','MA5','MA20'],textStyle:{color:'#9AA7B8',fontSize:11},top:2},
    tooltip:{trigger:'axis',confine:true,textStyle:{color:'#E6ECF5',fontSize:12},
      backgroundColor:'#141821',borderColor:'rgba(255,255,255,.16)',borderWidth:1,
      formatter:function(ps){
        var p=ps&&ps[0]; if(!p) return '';
        var b=bars[p.dataIndex]; if(!b) return '';
        var up=b.c>=b.o, col=up?SK_UP:SK_DN;
        return '<b>'+esc(p.axisValue||'')+'</b><br/>开 '+fmt(b.o)+'　收 <b style="color:'+col+'">'+fmt(b.c)+'</b><br/>'
          +'最低 '+fmt(b.l)+'　最高 '+fmt(b.h)+'<br/>量 '+Number(b.v).toLocaleString();
      }},
    xAxis:{type:'category',data:labels,boundaryGap:true,
      axisLabel:{color:'#7E93AA',fontSize:10,hideOverlap:true},
      axisLine:{lineStyle:{color:'rgba(255,255,255,.14)'}}},
    yAxis:{scale:true,position:'right',axisLabel:{color:'#7E93AA',fontSize:10},
      splitLine:{lineStyle:{color:'rgba(255,255,255,.06)'}}},
    dataZoom:[{type:'inside',start:0,end:100},
      {type:'slider',start:0,end:100,height:16,bottom:6,
        borderColor:'transparent',backgroundColor:'rgba(255,255,255,.03)',
        fillerColor:'rgba(242,181,68,.14)',textStyle:{color:'#7E93AA',fontSize:10}}],
    series:[
      {name:'日K',type:'candlestick',data:bars.map(function(b){ return [b.o,b.c,b.l,b.h]; }),
        itemStyle:{color:SK_UP,color0:SK_DN,borderColor:SK_UP,borderColor0:SK_DN}},
      {name:'MA5',type:'line',data:ma(5),showSymbol:false,lineStyle:{color:'#fbbf24',width:1.2}},
      {name:'MA20',type:'line',data:ma(20),showSymbol:false,lineStyle:{color:'#60a5fa',width:1.2}},
    ],
  });
}
function sk2DrawPnl(){
  var me=SK2.view&&SK2.view.me; if(!me) return;
  var rows=me.dayAssets||[]; if(rows.length<2) return;
  var el=document.getElementById('sk2PnlChart'); if(!el) return;
  var inst=echarts.init(el,null,{renderer:'canvas'});
  inst.setOption({
    animation:false,grid:{left:60,right:16,top:12,bottom:20},
    xAxis:{type:'category',data:rows.map(function(r){ return 'D'+r.day;}),
      axisLabel:{color:'#64748b',fontSize:10,hideOverlap:true},axisLine:{lineStyle:{color:'#334155'}}},
    yAxis:{type:'value',scale:true,axisLabel:{color:'#64748b',fontSize:10},
      splitLine:{lineStyle:{color:'rgba(51,65,85,.4)'}}},
    series:[{type:'line',data:rows.map(function(r){ return r.total;}),showSymbol:false,
      lineStyle:{color:'#fbbf24',width:1.5}}],
  },true);
}

/* ── 交互 ─────────────────────────────────────────────────────────── */
function stocks2Bind(st){
  var q=$('sk2Search'); if(q) q.oninput=function(){ sk2RenderAll(); };
  Array.prototype.forEach.call(document.querySelectorAll('[data-tabl]'),function(b){
    b.onclick=function(){ SK2.tabL=b.getAttribute('data-tabl'); sk2RenderLeft(); };
  });
  /* 分时/日K 切换：模板按钮用 data-charttab（无 id），按属性找并同步高亮 */
  Array.prototype.forEach.call(document.querySelectorAll('[data-charttab]'),function(b){
    b.onclick=function(){
      SK2.tab=b.getAttribute('data-charttab');
      Array.prototype.forEach.call(document.querySelectorAll('[data-charttab]'),function(x){
        x.className='sk2-tabbtn'+(x.getAttribute('data-charttab')===SK2.tab?' on':''); });
      sk2DrawChart();
    };
  });
  var qe=$('sk2Qty'); if(qe) qe.oninput=function(){ SK2.qty=parseInt(qe.value,10)||100; };
  Array.prototype.forEach.call(document.querySelectorAll('[data-sk2act]'),function(b){
    var act=b.getAttribute('data-sk2act');
    b.onclick=function(){
      if(act==='fav'){
        apiPost('/api/stocks2/favorite',{pass:S.PASS.id,sig:S.PASS.sig,sid:SK2.sel})
          .then(function(r){ return r.json(); })
          .then(function(d){ if(d.ok){ if(st.me) st.me.favorites=d.favorites; sk2RenderAll(); } });
        return;
      }
      if(act==='cancelall'){
        (st.myOrders||[]).forEach(function(o){
          apiPost('/api/stocks2/cancel',{pass:S.PASS.id,sig:S.PASS.sig,oid:o.oid}); });
        toast2('已全部撤单'); setTimeout(stocks2Fetch,600);
        return;
      }
      if(act==='reset'){
        if(confirm('重置账户将清空所有持仓和盈亏，恢复 10 万模拟点。确定？'))
          { /* 重置在 Python 端实现 */ }
        return;
      }
      /* buy / sell：限价委托 */
      if(SK2.busy) return;
      if(!S.PASS||!S.PASS.id){ roomStatus('stocks2Status','游客只读：请先在主站登录',true); return; }
      var price=parseFloat(($('sk2Price')||{}).value);
      var qty=parseInt(($('sk2Qty')||{}).value,10);
      if(!(price>0)||!(qty>0)){ roomStatus('stocks2Status','限价/数量要填好',true); return; }
      SK2.busy=true;
      apiPost('/api/stocks2/order',{pass:S.PASS.id,sig:S.PASS.sig,sid:SK2.sel,side:act,price:price,qty:qty})
        .then(function(r){ return r.json(); })
        .then(function(d){
          SK2.busy=false;
          var el=$('sk2TradeMsg');
          SK2.tradeMsg=d.ok?'<span class="up">'+(act==='buy'?'买入':'卖出')+'委托已提交（'+esc(d.oid)+'）'
            +(d.status==='已成'?' · 已成交':(d.status==='部成'?' · 部分成交':' · 已排队'))+'</span>'
            :'<span class="dn">'+esc(d.error||'委托被拒')+'</span>';
          if(el) el.innerHTML=SK2.tradeMsg;   /* 存 SK2，轮询重绘后回填，不被擦 */
          stocks2Fetch();
        })
        .catch(function(){ SK2.busy=false; roomStatus('stocks2Status','连不上了，稍后再试',true); });
    };
  });
}
function toast2(msg,isErr){
  var el=$('stocks2Status');
  if(el){ el.textContent=msg||''; el.className='composer-status'+(isErr?' err':(msg?' ok':'')); }
  clearTimeout(toast2._t);
  toast2._t=setTimeout(function(){ if(el) el.textContent=''; },3000);
}

/* ── 入口 ─────────────────────────────────────────────────────────── */
function stocks2StopPollPublic(){ stocks2StopPoll(); }
function renderStocks2(){
  var p=$('stocks2Panel');
  stocks2StopPoll(); SK2.key='';
  if(!p) return;
  p.innerHTML='<div id="stocks2Status" class="composer-status"></div><div id="stocks2Game"><div class="hint" style="display:block;margin:20px 0">行情加载中…（首次加载会预生成历史行情，稍等片刻）</div></div>';
  stocks2Fetch();
  stocks2StartPoll();
}
function stocks2FetchPublic(){ stocks2Fetch(); }

export { SK2, stocks2StopPollPublic as stocks2StopPoll, stocks2FetchPublic as stocks2Fetch, renderStocks2 };
