/* stocks.js — 模拟炒股前端（完整版，2026-11-13 自 stock2-dev 移植回主框架）
 * 行情由 gq/games/stocks.py 后端统一演算（多因子 + 订单簿撮合 + T + 1 + 涨跌停 +
 * 事件/停牌/公告），前端零随机：只做渲染与限价委托上行。
 * 约定：
 *  ① 登录直通：身份 = 主站通行证（S.PASS），登录状态点击进入即本人；游客可用
 *     页内登录面板（同源直调 /api/auth/login|register，不用跳回首页）；
 * ② 价格每 60s 一跳（等值推进、放慢频率），轮询 1s 拉快照，指纹跳过无变化重绘；
 * ③ A 股配色：涨红跌绿；分时点为红绿小方块；日 K 为真实日线 candlestick + MA；
 * ④ ECharts 走本地 vendor 按需加载（v1 同款），库缺失降级 SVG，绝不白屏；
 * ⑤ 学习卡文案提炼自本地金融教材包（OpenStax 经济学/金融学、Damodaran 估值）。
 * 交易规则（后端 gq/games/stocks.py）：限价委托、整手 100 股、涨跌停 ±10% 越界废单、
 * T+1（当日买入次日可卖、卖出资金日切可用）、佣金万 2.5 最低 5、印花税卖出 0.05%、
 * 模拟点独立记账（每人初始 10 万模拟点，与站内积分互不关联）。 */
import { $, esc } from './core.js';
import { S } from './store.js';
import { roomStatus } from './room.js';   // 仅用状态条； stocks 无房号，不用 roomTopHtml
import { apiPost } from './http.js';

var SK={view:null,poll:null,key:'',busy:false,sel:'ALHS',qty:100,tab:'daily',
        chart:null,ech:null,mountToken:0,tabL:'all',gainToast:false,pnlChart:null};
var SK_UP='#F0736F', SK_DN='#3FBF7F';   // A 股习惯：涨红跌绿

function stocksStopPoll(){ if(SK.poll){ clearInterval(SK.poll); SK.poll=null; } }
function stocksAuth(){
  return (S.PASS&&S.PASS.id&&S.PASS.sig)
    ?('?pass='+encodeURIComponent(S.PASS.id)+'&sig='+encodeURIComponent(S.PASS.sig)+'&sid='+encodeURIComponent(SK.sel))
    :('?sid='+encodeURIComponent(SK.sel));
}
function stocksFetch(){
  fetch('/api/stocks/state'+stocksAuth())
    .then(function(r){ return r.json(); })
    .then(function(d){ if(d&&d.ok&&d.state) stocksApply(d.state); })
    .catch(function(){ roomStatus('stocksStatus','行情拉取失败，稍后自动重试',true); });
}
function stocksStartPoll(){
  stocksStopPoll();
  SK.poll=setInterval(function(){
    if(S.view!=='stocks'||document.hidden) return;
    stocksFetch();
  },1000);
}
function stocksApply(st){
  SK.view=st;
  if(st.phase==='over'){ /* v1 兼容位：完整版无 over 状态 */ }
  /* 指纹只认「真的变了」的东西：serverNow/每秒 tick 不进指纹，避免整块重绘打断输入 */
  var key=JSON.stringify([st.day,st.market.map(function(m){ return [m.sid,m.price,m.chg,m.halted]; }),
    st.me,st.myOrdersAll,st.dragon,st.announcements.length]);
  if(key===SK.key) return;      // 无变化不重绘（不打断数量输入）
  SK.key=key;
  stocksRender();
  if(SK.chartTab==='minute') skDrawMinute(); else skDrawDaily();
  skDrawPnl();
}

/* ---------- 渲染 ---------- */
function skChgCls(chg){ return chg>0?' up':(chg<0?' dn':''); }
function skChgTxt(chg){ return (chg>0?'+':'')+chg.toFixed(2)+'%'; }
function fmt(n){ return n==null?'—':Number(n).toFixed(2); }
function skStock(sid){ var st=SK.view; return st?st.market.find(function(x){ return x.sid===sid; }):null; }
var SK_UP='#F0736F', SK_DN='#3FBF7F';   // A 股习惯：涨红跌绿

function stocksRender(){
  var st=SK.view, p=$('stocksPanel');
  if(!st||!p) return;
  if(SK.chart){ try{ SK.chart.dispose(); }catch(e){} SK.chart=null; }
  SK.mountToken++;
  var host=$('stocksGame');
  if(!host){ p.innerHTML='<div class="composer-status" id="stocksStatus"></div><div id="stocksGame"></div>'; }
  var me=st.me, authed=!!st.me;
  var m=skStock(SK.sel)||st.market[0];
  var html='<div class="section-title">模拟炒股 · 群友纸上交易所</div>'
    /* 顶栏：大盘指数/涨跌家数/资金/积分/钱包 */
    +'<div class="sk-topbar">'
    +'<span class="sk-topi">模拟大盘 <b class="num">'+Number(st.index).toFixed(2)+'</b> <span class="num '+skChgCls(st.indexChg)+'">'+skChgTxt(st.indexChg)+'</span></span>'
    +'<span class="sk-topi">涨跌家数 <b class="up">'+st.up+'</b>/<b class="flat">'+st.flat+'</b>/<b class="dn">'+st.down+'</b></span>'
    +(authed?'<span class="sk-topi">现金 <b class="num">'+fmt(me.cash)+'</b> · 总资产 <b class="num">'+fmt(me.total)+'</b></span>':'')
    +'<span class="sk-topi text-slate-500 text-xs">第 '+st.day+' 交易日 · tick '+st.tick+'/240'+(st.phase==='opencall'?' · 集合竞价中':'')+'</span>'
    +(authed?'':'')+'</div>'
    +'<div class="sk-annbar hint" style="display:block">'+esc((st.announcements&&st.announcements[0]||{}).text||'暂无公告')+'</div>';
  /* 三栏主体 */
  html+='<div class="sk-layout">'
    /* 左栏：搜索/自选/板块热度/龙虎榜 */
    +'<div class="sk-col-l">'
    +'<input id="skSearch" class="sk-input" placeholder="搜索：名称/代码，如 阿璃 / ALHS">'
    +'<div class="sk-tabs">'
    +'<button class="sk-tab'+(SK.tabL==='all'?' sel':'')+'" data-tabl="all">全部</button>'
    +'<button class="sk-tab'+(SK.tabL==='fav'?' sel':'')+'" data-tabl="fav">自选股</button>'
    +'<button class="sk-tab'+(SK.tabL==='sector'?' sel':'')+'" data-tabl="sector">板块热度</button>'
    +'<button class="sk-tab'+(SK.tabL==='dragon'?' sel':'')+'" data-tabl="dragon">龙虎榜</button></div>'
    +'<div id="skLeft" class="sk-list"></div>'
    +'<div class="sk-k">板块热度榜（板块内平均涨幅）</div><div id="skSector" class="sk-list"></div>'
    +'<div class="sk-k">简易龙虎榜（当日成交额 Top5）</div><div id="skDragon" class="sk-list"></div>'
    +'</div>'
    /* 中栏：个股头部/分时·日K/五档 */
    +'<div class="sk-col-m" id="skMid">'
    +'<div id="skHeadBox"></div>'
    +'<div id="skChartBox"></div>'
    +'<div class="sk-k">五档盘口（做市商报价 + 群友挂单排队 + 涨跌停封单）</div><div id="skBook" class="sk-book"></div>'
    +'<div class="sk-k">板块热度</div><div id="skSectorM" class="sk-roww"></div>'
    +'</div>'
    /* 右栏：下单/委托/持仓/成交 */
    +'<div class="sk-col-r">'
    +(authed
      ?'<div class="sk-panel"><div class="sk-k">限价委托（T+1 · 整手 '+st.unit+' 股 · ±'+Math.round(st.priceLimit*100)+'%）</div>'
        +'<div class="sk-form"><label>限价<input id="skPrice" type="number" step="0.01" value="'+fmt(m.price)+'"></label>'
        +'<label>数量<input id="skQty" type="number" step="'+st.unit+'" value="'+SK.qty+'"></label></div>'
        +'<div id="skOrdHint" class="sk-hint">—</div>'
        +'<div class="sk-btns"><button class="btn primary" data-skact="buy">买入</button>'
        +'<button class="btn" data-skact="sell">卖出</button></div>'
        +'<div id="skTradeMsg" class="sk-msg"></div></div>'
      :'<div class="sk-panel"><div class="sk-k">游客只读</div><div class="hint">登录通行证后领 <b>10 万</b> 模拟点并绑定站内积分。</div>'
        +'<div class="sk-btns"><a class="btn primary" data-go="home">去主站登录 →</a></div></div>')
    +'<div class="sk-panel"><div class="sk-k">今日委托队列 <button class="sk-mini" data-skact="cancelall">全撤</button></div><div id="skOrders"></div></div>'
    +'<div class="sk-panel"><div class="sk-k">持仓面板（浮盈亏随行情跳动）</div><div id="skHoldings"></div></div>'
    +'<div class="sk-panel"><div class="sk-k">今日成交</div><div id="skTrades"></div></div>'
    +'</div></div>'
    /* 底部：交割单/盈亏统计/公告 */
    +'<div class="sk-bottom2">'
    +'<div class="sk-panel"><div class="sk-k">完整交割单（佣金万2.5最低5 · 印花税卖出0.05%）</div><div id="skDeals"></div></div>'
    +'<div class="sk-panel"><div class="sk-k">盈亏统计（每日收盘总资产曲线）</div><div id="skPnlChart" style="height:170px"></div>'
    +'<div id="skPnlStat" class="sk-stat"></div></div>'
    +'</div>'
    +'<div class="sk-panel sk-annlist"><div class="sk-k">公告推送（业绩/政策/停复牌 · 全群同步）</div><div id="skAnns"></div></div>'
    +skLearn()
    +'<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-skact="refresh">手动刷新行情</button></div>';
  host.innerHTML=html;
  stocksBind(st);
  skRenderAll();
  skDrawChart();
  skDrawPnl();
}

/* ── 左栏（全部/自选/板块热度/龙虎榜）───────────────────────────────── */
function skRenderLeft(){
  var st=SK.view; if(!st) return;
  var el=$('skLeft'); if(!el) return;
  var q=($('skSearch')||{}).value||'';
  var favSet={}; ((st.me&&st.me.favorites)||[]).forEach(function(x){ favSet[x]=1; });
  if(SK.tabL==='sector'){
    el.innerHTML=st.sectorHeat.map(function(x){
      return '<div class="sk-row"><span>'+esc(x.name)+'</span><span class="num '+skChgCls(x.avg)+'">'+skChgTxt(x.avg)+'</span></div>'; }).join('');
    return;
  }
  if(SK.tabL==='dragon'){
    var rows=(st.dragon&&st.dragon.rows)||[];
    el.innerHTML=rows.length?rows.map(function(r,i){
      return '<div class="sk-row"><span>'+(i+1)+'. '+esc(r.name)+'</span><span class="num">'+Number(r.amount).toLocaleString()+'</span></div>'; }).join('')
      :'<div class="hint">当日还没有成交（龙虎榜实时更新）</div>';
    return;
  }
  var ql=q.toLowerCase();
  var rows=st.market.filter(function(x){
    return (SK.tabL==='all'||favSet[x.sid])&&(!ql||x.name.toLowerCase().includes(ql)||x.sid.toLowerCase().includes(ql)); });
  if(!rows.length) rows=st.market;
  el.innerHTML=rows.map(function(x){
    var star=favSet[x.sid]?' ★':'';
    return '<div class="sk-row cursor'+(x.sid===SK.sel?' sel':'')+'" data-pick="'+x.sid+'">'
      +'<span>'+esc(x.name)+star+' <span class="text-xs text-slate-600">'+x.sid+'</span>'
      +(x.halted?'<span class="text-xs up ml-1">停</span>':'')+'</span>'
      +'<span class="num">'+fmt(x.price)+' <span class="text-xs '+skChgCls(x.chg)+'">'+skChgTxt(x.chg)+'</span></span></div>'; }).join('');
  Array.prototype.forEach.call(el.querySelectorAll('[data-pick]'),function(e){
    e.onclick=function(){ SK.sel=e.getAttribute('data-pick'); skRenderAll(); skDrawChart(); };
  });
  // 板块热度（左栏+中栏共用数据）
  var sh=$('skSector');
  if(sh) sh.innerHTML=st.sectorHeat.map(function(x){
    return '<div class="sk-row"><span>'+esc(x.name)+'</span><span class="num '+skChgCls(x.avg)+'">'+skChgTxt(x.avg)+'</span></div>'; }).join('');
  var shm=$('skSectorM');
  if(shm) shm.innerHTML=st.sectorHeat.map(function(x){
    return '<div class="sk-row"><span>'+esc(x.name)+' <span class="text-xs text-slate-600">'+x.count+' 只</span></span><span class="num '+skChgCls(x.avg)+'">'+skChgTxt(x.avg)+'</span></div>'; }).join('');
  var dg=$('skDragon');
  if(dg){
    var rows=(st.dragon&&st.dragon.rows)||[];
    dg.innerHTML=rows.length?rows.map(function(r,i){
      return '<div class="sk-row"><span>'+(i+1)+'. '+esc(r.name)+'</span><span class="num">'+Number(r.amount).toLocaleString()+'</span></div>'; }).join('')
      :'<div class="hint">当日还没有成交（实时更新）</div>';
  }
}
/* ── 个股头部 + 五档盘口 ──────────────────────────────────────────── */
function skRenderHead(){
  var st=SK.view, t=skStock(SK.sel); if(!t) return;
  var head=$('skHeadBox');
  if(head){
    head.innerHTML='<div class="sk-stockhead'+(t.halted?' halted':'')+'">'
      +'<b>'+esc(t.name)+'</b><span class="text-xs text-slate-500">'+t.sid+'</span>'
      +'<b class="num sk-price '+skChgCls(t.chg)+'">'+fmt(t.price)+'</b>'
      +'<span class="num '+skChgCls(t.chg)+'">'+skChgTxt(t.chg)+'</span>'
      +(t.halted?'<span class="sk-halt">停牌</span>':'')
      +'<span class="hint">涨停 '+fmt(t.upLimit)+' · 跌停 '+fmt(t.dnLimit)+' · 今开 '+(t.open==null?'—':fmt(t.open))+' · 最高 '+fmt(t.high)+' · 最低 '+fmt(t.low)+' · 换手 '+fmt(t.turnover)+'% · 量比 '+fmt(t.volRatio)+'</span>'
      +(st.me?'<button class="sk-mini" data-skact="fav">'+(((st.me.favorites||[]).includes(SK.sel))?'★ 已自选':'★ 加自选')+'</button>':'')+'</div>';
  }
}
/* 五档盘口（做市商档位 + 玩家挂单排队 + 涨跌停封单标记） */
function skRenderBook(){
  var st=SK.view; if(!st||!st.sel||!st.sel.book) return;
  var q=st.sel.book, qu=st.sel.queue||{bids:{},asks:{}};
  var el=$('skBook'); if(!el) return;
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
function skRenderPanels(){
  var st=SK.view, me=st.me;
  // 委托队列
  var el=$('skOrders');
  if(el){
    var live=st.myOrders||[];
    el.innerHTML=live.length?live.map(function(o){
      return '<div class="sk-row"><span>'+(o.side==='buy'?'<span class="up">买</span>':'<span class="dn">卖</span>')+' '+esc(o.name)+' '+fmt(o.price)+'×'+(o.qty-o.filled)+'/'+o.qty
        +(o.status==='部成'?' <span class="text-xs text-amber-400">部成</span>':'')+'</span>'
        +'<button class="sk-mini" data-cancel="'+o.oid+'">撤</button></div>'; }).join('')
      :'<div class="hint">无在途委托</div>';
    Array.prototype.forEach.call(el.querySelectorAll('[data-cancel]'),function(b){
      b.onclick=function(){
        apiPost('/api/stocks/cancel',{pass:S.PASS.id,sig:S.PASS.sig,oid:b.getAttribute('data-cancel')})
          .then(function(r){ return r.json(); })
          .then(function(d){ toast2(d.ok?'已撤单':(d.error||'撤单失败'),!d.ok); skFetch(); });
      };
    });
  }
  // 持仓
  var hl=$('skHoldings');
  if(hl){
    var hs=me?me.holdings:[];
    hl.innerHTML=hs.length?hs.map(function(h){
      return '<div class="sk-row cursor" data-hold="'+h.sid+'"><span>'+esc(h.name)+' '+h.qty+'股'
        +(h.avail<h.qty?' <span class="text-xs text-amber-400">可卖'+h.avail+'</span>':'')+'</span>'
        +'<span class="num">'+fmt(h.price)+' <span class="text-xs '+skChgCls(h.pl)+'">'+(h.pl>0?'+':'')+fmt(h.pl)+'</span></span></div>'; }).join('')
      :'<div class="hint">空仓</div>';
    Array.prototype.forEach.call(hl.querySelectorAll('[data-hold]'),function(e){
      e.onclick=function(){ SK.sel=e.getAttribute('data-hold'); skRenderAll(); skDrawChart(); };
    });
  }
  // 今日成交
  var td=$('skTrades');
  if(td){
    var ts=me?(me.trades||[]).filter(function(t){ return t.day===st.day; }):[];
    td.innerHTML=ts.length?ts.map(function(t){
      return '<div class="sk-row"><span>'+(t.side==='buy'?'<span class="up">买</span>':'<span class="dn">卖</span>')+' '+esc(t.name)+'</span>'
        +'<span class="num text-xs">'+fmt(t.price)+'×'+t.qty+' 费'+fmt(t.commission+t.tax)+'</span></div>'; }).join('')
      :'<div class="hint">今日暂无成交</div>';
  }
  // 交割单
  var dl=$('skDeals');
  if(dl){
    var all=me?(me.trades||[]):[];
    dl.innerHTML=all.length?'<table class="sk-table"><tr><th class="text-left">日</th><th>标的</th><th>方向</th><th>价格</th><th>数量</th><th>金额</th><th>佣金</th><th>印花税</th></tr>'
      +all.map(function(t){
        return '<tr><td class="text-left">D'+t.day+'</td><td class="text-center">'+esc(t.name)+'</td>'
          +'<td class="text-center '+(t.side==='buy'?'up':'dn')+'">'+(t.side==='buy'?'买入':'卖出')+'</td>'
          +'<td class="num text-right">'+fmt(t.price)+'</td><td class="num text-right">'+t.qty+'</td>'
          +'<td class="num text-right">'+fmt(t.amount)+'</td><td class="num text-right">'+fmt(t.commission)+'</td>'
          +'<td class="num text-right">'+fmt(t.tax)+'</td></tr>'; }).join('')+'</table>'
      :'<div class="hint">还没有交割记录</div>';
  }
  // 盈亏统计头部
  var pn=$('skPnlStat');
  if(pn&&me){
    pn.innerHTML='总资产 <b class="num">'+fmt(me.total)+'</b> · 总收益率 <b class="num '+skChgCls(me.ret)+'">'+skChgTxt(me.ret)
      +'</b> · 已实现 <b class="num '+skChgCls(me.realized)+'">'+(me.realized>0?'+':'')+fmt(me.realized)+'</b> · 累计费用 <b class="num">'+fmt(me.fees)+'</b>';
  }
  // 下单提示
  var oh=$('skOrdHint');
  if(oh&&me){
    var t=skStock(SK.sel);
    var pos=me.holdings.find(function(h){ return h.sid===SK.sel; });
    oh.innerHTML=t?('涨停 '+fmt(t.upLimit)+' / 跌停 '+fmt(t.dnLimit)+' · 可用 '+fmt(me.availCash)
      +(pos?' · 可卖 '+pos.avail+' 股（T+1）':' · 未持仓')):'—';
  }
  // 公告列表
  var an=$('skAnns');
  if(an) an.innerHTML=(st.announcements||[]).map(function(a){
    return '<div class="sk-annrow"><span class="text-slate-500">D'+a.day+'</span> '+esc(a.text)+'</div>'; }).join('')
    ||'<div class="hint">暂无公告</div>';
  // 个股头部（含自选按钮）
  var hd=$('skHeadBox');
  if(hd){
    var t=skStock(SK.sel);
    if(t){
      var favs=(me&&me.favorites)||[];
      hd.innerHTML='<div class="sk-stockhead"><b>'+esc(t.name)+'</b><span class="text-xs text-slate-500">'+t.sid+'</span>'
        +'<b class="num sk-price '+skChgCls(t.chg)+'">'+fmt(t.price)+'</b>'
        +'<span class="num '+skChgCls(t.chg)+'">'+skChgTxt(t.chg)+'</span>'
        +(t.halted?'<span class="sk-halt">停牌</span>':'')
        +'<span class="hint">涨停 '+fmt(t.upLimit)+' · 跌停 '+fmt(t.dnLimit)+' · 今开 '+(t.open==null?'—':fmt(t.open))+' · 最高 '+fmt(t.high)+' · 最低 '+fmt(t.low)+' · 换手 '+fmt(t.turnover)+'% · 量比 '+fmt(t.volRatio)+'</span>'
        +(me?'<button class="sk-mini" data-skact="fav">'+(favs.includes(SK.sel)?'★ 已自选':'★ 加自选')+'</button>':'')+'</div>';
    }
  }
}

/* ── 图表（echarts：分时 line+红绿方块+均价；日K candlestick+MA5/20）────── */
/* 首屏不背 1MB：只有进炒股视图才注入本地 vendor 的 UMD 包，且全程只加载一次 */
function skEnsureEcharts(){
  if(window.echarts) return Promise.resolve(true);
  if(SK.ech) return SK.ech;
  SK.ech=new Promise(function(res){
    var s=document.createElement('script');
    s.src='/vendor/echarts.min.js';
    s.onload=function(){ res(!!window.echarts); };
    s.onerror=function(){ SK.ech=null; res(false); };
    document.head.appendChild(s);
  });
  return SK.ech;
}
function skMount(box,option){
  var tok=SK.mountToken;
  skEnsureEcharts().then(function(ok){
    if(tok!==SK.mountToken||!$('skChart')) return;
    var box2=$('skChart');
    if(!ok){ box2.innerHTML=skFallbackSvg(option); return; }
    if(SK.chart){ try{ SK.chart.dispose(); }catch(e){} SK.chart=null; }
    SK.chart=window.echarts.init(box2,null,{renderer:'canvas'});
    SK.chart.setOption(option);
  }).catch(function(){});
}
function skDrawChart(){
  if(!SK.view||!$('skChart')) return;
  if(SK.tab==='minute') skDrawMinute(); else skDrawDaily();
}
/* 分时：价格线 + 红绿小方块（较前一刻涨红跌绿）+ 均价虚线 + 昨收点线 */
function skDrawMinute(){
  var st=SK.view; if(!st||!st.sel) return;
  var sel=st.sel, ticks=(sel.ticks||[]).filter(function(t){ return !t.halt; });
  if(ticks.length<2){ var box=$('skChart'); if(box) box.innerHTML='<div class="hint" style="display:block;text-align:center;padding-top:60px">行情攒够两点才画图（每 '+st.bucketSecs+'s 一跳）</div>'; return; }
  var prevClose=(st.market.find(function(x){ return x.sid===sel.sid; })||{}).prevClose||0;
  var labels=ticks.map(function(t){ return String(Math.floor(t.b/60)).padStart(2,'0')+':'+String(t.b%60).padStart(2,'0'); });
  var dotColor=ticks.map(function(t,i){ return (i===0?t.p>=prevClose:t.p>=ticks[i-1].p)?'#ef4444':'#22c55e'; });
  var sp=0,sv=0; var avg=ticks.map(function(t,i){ sp+=t.p*t.v; sv+=t.v; return sv?+(sp/sv).toFixed(3):t.p; });
  var m=skStock(sel.sid)||{};
  skMount($('skChart'),{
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
/* 日K：真实日线 candlestick + MA5/MA20（130 根历史 + 实时聚合，dataZoom 浏览） */
function skDrawDaily(){
  var st=SK.view; if(!st||!st.sel) return;
  var bars=(st.sel.bars||[]).slice(-90);
  if(bars.length<2){ return; }
  var labels=bars.map(function(b){ return 'D'+b.d; });
  var ma=function(n){
    return bars.map(function(_,i){
      if(i<n-1) return null;
      var acc=0; for(var j=i-n+1;j<=i;j++) acc+=bars[j].c;
      return +(acc/n).toFixed(3); });
  };
  skMount($('skChart'),{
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
/* 盈亏统计：每日收盘总资产曲线 */
function skDrawPnl(){
  var me=SK.view&&SK.view.me; if(!me) return;
  var rows=me.dayAssets||[]; if(rows.length<2) return;
  var el=document.getElementById('skPnlChart'); if(!el) return;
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
function skBindShell(st){
  var q=$('skSearch'); if(q) q.oninput=function(){ skRenderLeft(); };
  Array.prototype.forEach.call(document.querySelectorAll('[data-tabl]'),function(b){
    b.onclick=function(){ SK.tabL=b.getAttribute('data-tabl'); skRenderLeft(); };
  });
  var tm=$('tabMinute'); if(tm) tm.onclick=function(){ SK.tab='minute'; skDrawChart(); };
  var td=$('tabDaily'); if(td) td.onclick=function(){ SK.tab='daily'; skDrawChart(); };
  var qe=$('skQty'); if(qe) qe.oninput=function(){ SK.qty=parseInt(qe.value,10)||SK.qty; };
  Array.prototype.forEach.call(document.querySelectorAll('[data-skact]'),function(b){
    var act=b.getAttribute('data-skact');
    b.onclick=function(){
      if(act==='refresh'){ stocksFetch(); return; }
      if(act==='fav'){
        apiPost('/api/stocks/favorite',{pass:S.PASS.id,sig:S.PASS.sig,sid:SK.sel})
          .then(function(r){ return r.json(); })
          .then(function(d){ if(d.ok){ st.me.favorites=d.favorites; skRenderAll(); } });
        return;
      }
      if(act==='cancelall'){
        (st.myOrders||[]).forEach(function(o){
          apiPost('/api/stocks/cancel',{pass:S.PASS.id,sig:S.PASS.sig,oid:o.oid}); });
        toast2('已全部撤单'); setTimeout(stocksFetch,600);
        return;
      }

      /* buy / sell：限价委托 */
      if(SK.busy) return;
      if(!S.PASS||!S.PASS.id){ roomStatus('stocksStatus','游客只读：请先在主站登录（右上角登录）',true); return; }
      var price=parseFloat(($('skPrice')||{}).value);
      var qty=parseInt(($('skQty')||{}).value,10);
      if(!(price>0)||!(qty>0)){ roomStatus('stocksStatus','限价/数量要填好',true); return; }
      SK.busy=true;
      apiPost('/api/stocks/order',{pass:S.PASS.id,sig:S.PASS.sig,sid:SK.sel,side:act,price:price,qty:qty})
        .then(function(r){ return r.json(); })
        .then(function(d){
          SK.busy=false;
          var el=$('skTradeMsg');
          if(el) el.innerHTML=d.ok?'<span class="up">'+(act==='buy'?'买入':'卖出')+'委托已提交（'+esc(d.oid)+'）'
            +(d.status==='已成'?' · 已成交':(d.status==='部成'?' · 部分成交':' · 已排队'))+'</span>'
            :'<span class="dn">'+esc(d.error||'委托被拒')+'</span>';
          skFetch();
        })
        .catch(function(){ SK.busy=false; roomStatus('stocksStatus','连不上了，稍后再试',true); });
    };
  });
}
function toast2(msg,isErr){
  var el=$('stocksStatus');
  if(el){ el.textContent=msg||''; el.className='composer-status'+(isErr?' err':(msg?' ok':'')); }
  clearTimeout(toast2._t);
  toast2._t=setTimeout(function(){ if(el) el.textContent=''; },3000);
}
/* 金融学习卡：提炼自本地教材包（OpenStax 经济学/金融学、Damodaran 估值讲义） */
function skLearn(){
  var cards=[
    ['复利与 72 法则','年化 8% → 72/8 = 9 年翻一倍。反过来，年化 18% 的信用卡债约 4 年翻倍——复利对负债同样凶猛。','别用算术平均看收益：+50% 再 −50% 实际亏 25%（几何 < 算术）。'],
    ['价格是供需碰出来的','台风减产→蔬菜供给左移→涨价；演唱会门票供给固定→只能靠价格出清。「菜比肉贵」不是黑心，是供需变了。','别混淆「需求量变化」（沿曲线移动）与「需求变化」（整条曲线移动）。'],
    ['短期涨跌≈随机游走','本模拟器的价格就是漂移+波动的随机游走：短期方向是噪音，长期才看漂移与价值回归。','把模拟器的规律当「预测」是最常见的自欺——它展示的是可能世界的分布。'],
    ['K 线与均线','一根 K 线记开高低收；MA 上穿称金叉（转强信号），下穿死叉。放量突破更可信。','技术指标是概率暗示不是水晶球：金叉胜率略高于抛硬币就不错，必须配止损纪律。'],
    ['PE：几年回本','市盈率 = 股价÷每股收益，必须配增长读；跨行业比 PE 是新手第一坑。','周期股利润顶点时 PE 最低，但盈利马上要崩——「低 PE」可能是最贵的时候。'],
    ['损失厌恶与处置效应','亏 100 的痛 ≈ 赚 100 的爽的 2 倍（卡尼曼）。人们砍掉冠军、死扛垃圾（处置效应）。','对策是规则代替感觉：买入前写好「什么情况卖」，少看盘。'],
  ];
  return '<details class="sk-learn"><summary>📘 学点金融再下单（9 章 31 讲的浓缩卡）</summary>'
    +'<div class="sk-cards">'+cards.map(function(c){
      return '<div class="sk-card"><b>'+c[0]+'</b><p>'+c[1]+'</p><p class="sk-warn">⚠ '+c[2]+'</p></div>'; }).join('')+'</div>'
    +'<div class="sk-links">延伸阅读（免费）：'
    +'<a href="https://openstax.org/details/books/principles-economics-3e" target="_blank" rel="noopener">OpenStax 经济学原理 3e</a> · '
    +'<a href="https://openstax.org/details/books/principles-finance" target="_blank" rel="noopener">OpenStax 金融学原理</a> · '
    +'<a href="https://www.investopedia.com" target="_blank" rel="noopener">Investopedia 术语库</a></div>'
    +'<div class="hint" style="display:block;margin-top:6px">本模拟器价格参数为教学设定（波动高于真实市场）；模拟点独立于站内积分，不构成任何投资建议。</div></details>';
}
function renderStocks(){
  var p=$('stocksPanel');
  stocksStopPoll(); SK.key='';
  if(!p) return;
  p.innerHTML='<div class="composer-status" id="stocksStatus"></div><div id="stocksGame"><div class="hint" style="display:block;margin:20px 0">行情加载中…（首次加载会预生成历史行情，稍等片刻）</div></div>';
  stocksFetch();
  stocksStartPoll();
}
export { SK, stocksStopPoll, stocksFetch, renderStocks };
