/* stocks.js — 模拟炒股前端（模拟盘教学：行情/交易/排行榜/金融学习卡）
 * 依赖：core.js（$/esc）、store.js（S）、http.js（apiPost 的 403 needRegister 自动弹注册框）、room.js（roomStatus/ptsSet 不用——模拟点独立于站内积分）
 * 约定：
 *  ① 模拟点与站内积分完全隔离：顶栏积分药丸不动，本视图自管「现金/持仓/总资产」；
 * ② 价格每 30s 一个 tick（服务端确定性因子演化），本视图 10s 轻轮询拉快照，
 *    状态指纹跳过无变化重绘（防重绘打断输入，lianli 同款坑）；
 * ③ 涨跌颜色按 A 股习惯：涨红跌绿；
 * ④ 学习卡文案提炼自本地金融教材包（OpenStax 经济学/金融学、Damodaran 估值），
 *    附外链；模拟参数比真实市场躁动，卡里已注明。 */
import { $, esc } from './core.js';
import { S } from './store.js';
import { roomStatus } from './room.js';   // 仅用状态条； stocks 无房号，不用 roomTopHtml
import { apiPost } from './http.js';

var SK={view:null,poll:null,key:'',busy:false,sel:'mykj',qty:100};
var SK_AUTH='';

function stocksStopPoll(){ if(SK.poll){ clearInterval(SK.poll); SK.poll=null; } }
function stocksAuth(){
  return (S.PASS&&S.PASS.id&&S.PASS.sig)?'?pass='+encodeURIComponent(S.PASS.id)+'&sig='+encodeURIComponent(S.PASS.sig):'';
}
function stocksFetch(){
  fetch('/api/stocks/state'+stocksAuth())
    .then(function(r){ return r.json(); })
    .then(function(d){ if(d&&d.state) stocksApply(d.state); })
    .catch(function(){ roomStatus('stocksStatus','行情拉取失败，稍后自动重试',true); });
}
function stocksStartPoll(){
  stocksStopPoll();
  SK.poll=setInterval(function(){
    if(S.view!=='stocks'||document.hidden) return;
    stocksFetch();
  },10000);
}
function stocksApply(st){
  SK.view=st;
  var key=JSON.stringify([st.market.map(function(m){ return [m.id,m.price,m.open,m.hist.length]; }),
    st.me,st.top,st.serverNow]);
  if(key===SK.key) return;      // 无变化不重绘（不打断数量输入）
  SK.key=key;
  stocksRender();
}

/* ---------- 渲染 ---------- */
function skChgCls(chg){ return chg>0?' up':(chg<0?' dn':''); }
function skChgTxt(chg){ return (chg>0?'+':'')+chg.toFixed(2)+'%'; }
/* 行情 K 线（蜡烛图）：hist 是每 30s 一个真实报价点，系统没有逐笔成交的最高/最低价，
   所以按窗口聚合成蜡烛：open=窗口首价、close=窗口末价、high/low=窗口内真实极值。
   全部取自已有序列，不编造数据、不改后端；最多 60 根，点多了自动放大窗口。
   涨红跌绿沿用 A 股习惯，横向虚线仍是今开。 */
function skChart(m){
  var h=m.hist||[]; if(h.length<2) return '';
  var W=600,H=150,pad=6;
  var op=(m.open==null?h[0]:m.open);          // 今开也纳入值域，别让虚线跑出画框
  var lo=Math.min.apply(null,h.concat([op])), hi=Math.max.apply(null,h.concat([op]));
  if(hi-lo<1e-9){ hi=lo+1; }
  var y=function(v){ return H-pad-(H-2*pad)*(v-lo)/(hi-lo); };
  var step=Math.max(2,Math.ceil(h.length/60)), bars=[];
  for(var s=0;s<h.length;s+=step){
    var w=h.slice(s,Math.min(s+step,h.length));
    bars.push({o:w[0],c:w[w.length-1],hi:Math.max.apply(null,w),lo:Math.min.apply(null,w)});
  }
  var slot=(W-2*pad)/bars.length, bw=Math.max(2,Math.min(slot*0.58,14));
  var candles=bars.map(function(b,i){
    var cx=pad+slot*(i+0.5), cls=(b.c>=b.o?'up':'dn');
    var yo=y(b.o), yc=y(b.c), top=Math.min(yo,yc), bh=Math.max(1.6,Math.abs(yc-yo));
    return '<g class="sk-candle '+cls+'">'
      +'<line x1="'+cx.toFixed(1)+'" y1="'+y(b.hi).toFixed(1)+'" x2="'+cx.toFixed(1)+'" y2="'+y(b.lo).toFixed(1)+'"/>'
      +'<rect x="'+(cx-bw/2).toFixed(1)+'" y="'+top.toFixed(1)+'" width="'+bw.toFixed(1)
      +'" height="'+bh.toFixed(1)+'" rx=".8"/></g>';
  }).join('');
  var oy=y(op);
  return '<svg class="sk-chart" viewBox="0 0 '+W+' '+H+'" preserveAspectRatio="none" aria-hidden="true">'
    +'<line x1="0" y1="'+oy.toFixed(1)+'" x2="'+W+'" y2="'+oy.toFixed(1)+'" class="sk-open"/>'
    +candles+'</svg>'
    +'<div class="sk-range mono">最高 '+hi.toFixed(2)+' · 最低 '+lo.toFixed(2)+'</div>';
}
function skMarketTabs(st){
  return '<div class="sk-tabs">'+st.market.map(function(m){
    var sel=(SK.sel===m.id)?' sel':'';
    return '<button type="button" class="sk-tab'+sel+skChgCls(m.chg)+'" data-skstock="'+m.id+'">'
      +'<b>'+esc(m.name)+'</b><span class="mono">'+m.price.toFixed(2)+'</span>'
      +'<span class="mono">'+skChgTxt(m.chg)+'</span></button>';
  }).join('')+'</div>';
}
function skHoldings(st){
  var me=st.me;
  if(!me) return '<div class="hint" style="display:block;margin:8px 0">登录通行证后自动开户，送 <b>'+st.startCash+'</b> 模拟点。</div>';
  var rows=me.holdings.map(function(hd){
    var cls=hd.pl>0?'up':(hd.pl<0?'dn':'');
    return '<tr><td>'+esc(hd.name)+'</td><td class="mono">'+hd.shares+'</td>'
      +'<td class="mono">'+hd.cost.toFixed(2)+'</td><td class="mono">'+hd.price.toFixed(2)+'</td>'
      +'<td class="mono '+cls+'">'+(hd.pl>0?'+':'')+hd.pl.toFixed(2)+'</td></tr>';
  }).join('');
  var retCls=me.ret>0?'up':(me.ret<0?'dn':'');
  return '<div class="sk-acct">'
    +'<div><span class="sk-k">现金</span><b class="mono">'+me.cash.toFixed(2)+'</b></div>'
    +'<div><span class="sk-k">总资产</span><b class="mono">'+me.total.toFixed(2)+'</b></div>'
    +'<div><span class="sk-k">总收益</span><b class="mono '+retCls+'">'+skChgTxt(me.ret)+'</b></div>'
    +'<div><span class="sk-k">已实现</span><b class="mono '+(me.realized>0?'up':(me.realized<0?'dn':''))+'">'+(me.realized>0?'+':'')+me.realized.toFixed(2)+'</b></div>'
    +'<div><span class="sk-k">交易笔数</span><b class="mono">'+me.trades+'</b></div></div>'
    +(me.holdings.length
      ?'<table class="sk-hold"><tr><th>持仓</th><th>股数</th><th>成本</th><th>现价</th><th>浮盈亏</th></tr>'+rows+'</table>'
      :'<div class="hint" style="display:block;margin:8px 0">空仓中。选一只股票，练一手。</div>');
}
function skTop(st){
  return '<div class="sk-top"><div class="tbl-log-h">总资产排行（初始 '+st.startCash+'）</div>'
    +(st.top.length?st.top.map(function(r,i){
      var cls=r.ret>0?'up':(r.ret<0?'dn':'');
      return '<div class="d-item"><b>'+(i+1)+'. '+esc(r.name)+'</b><span class="mono">'+r.total.toFixed(2)+'</span>'
        +'<span class="mono '+cls+'">'+skChgTxt(r.ret)+'</span></div>';
    }).join(''):'<div class="empty">还没有人开户，第一名虚位以待。</div>')+'</div>';
}
// 金融学习卡：提炼自本地教材包（OpenStax 经济学/金融学、Damodaran 估值讲义）
function skLearn(){
  var cards=[
    ['复利与 72 法则','年化 8% → 72/8 = 9 年翻一倍。反过来，年化 18% 的信用卡债约 4 年翻倍——复利对负债同样凶猛。','别用算术平均看收益：+50% 再 −50% 实际亏 25%（几何 < 算术）。'],
    ['价格是供需碰出来的','台风减产→蔬菜供给左移→涨价；演唱会门票供给固定→只能靠价格出清。「菜比肉贵」不是黑心，是供需变了。','别混淆「需求量变化」（沿曲线移动）与「需求变化」（整条曲线移动）。'],
    ['短期涨跌≈随机游走','本模拟器的价格就是几何随机游走（漂移+波动）：短期方向是噪音，长期才看漂移。真实市场同理，且更难。','把模拟器的规律当「预测」是最常见的自欺——它展示的是可能世界的分布。'],
    ['K 线与均线','一根 K 线记开高低收；MA 上穿称金叉（转强信号），下穿死叉。放量突破更可信。','技术指标是概率暗示不是水晶球：金叉胜率略高于抛硬币就不错，必须配止损纪律。'],
    ['PE：几年回本','市盈率 = 股价÷每股收益。银行 5 倍 vs 白酒 30 倍可以同时「合理」——PE 必须配增长（g）读，跨行业比 PE 是新手第一坑。','周期股利润顶点时 PE 最低，但盈利马上要崩——「低 PE」可能是最贵的时候。'],
    ['损失厌恶与处置效应','亏 100 的痛 ≈ 赚 100 的爽的 2 倍（卡尼曼 λ≈2.25）。于是人们砍掉冠军、死扛垃圾（处置效应）。','对策是规则代替感觉：买入前写好「什么情况卖」，少看盘。'],
  ];
  return '<details class="sk-learn"><summary>📘 学点金融再下单（9 章 31 讲的浓缩卡）</summary>'
    +'<div class="sk-cards">'+cards.map(function(c){
      return '<div class="sk-card"><b>'+c[0]+'</b><p>'+c[1]+'</p><p class="sk-warn">⚠ '+c[2]+'</p></div>';
    }).join('')+'</div>'
    +'<div class="sk-links">延伸阅读（免费）：'
    +'<a href="https://openstax.org/details/books/principles-economics-3e" target="_blank" rel="noopener">OpenStax 经济学原理 3e</a> · '
    +'<a href="https://openstax.org/details/books/principles-finance" target="_blank" rel="noopener">OpenStax 金融学原理</a> · '
    +'<a href="https://www.investopedia.com" target="_blank" rel="noopener">Investopedia 术语库</a></div>'
    +'<div class="hint" style="display:block;margin-top:6px">本模拟器价格参数为教学设定（波动高于真实市场），模拟点与站内积分无关、不可兑现，不构成任何投资建议。</div></details>';
}
function stocksRender(){
  var st=SK.view, p=$('stocksPanel');
  if(!st||!p) return;
  var host=$('stocksGame');
  var m=null;
  for(var i=0;i<st.market.length;i++){ if(st.market[i].id===SK.sel){ m=st.market[i]; break; } }
  if(!m){ m=st.market[0]; SK.sel=m.id; }
  var canTrade=!!(st.me);
  var qty=Math.max(1,parseInt(SK.qty,10)||1);
  var est=Math.round(qty*m.price*100)/100;
  var fee=Math.max(st.feeMin,Math.round(est*st.feeRate*100)/100);
  var html='<div class="section-title">模拟炒股 · 群友纸上交易所</div>'
    +'<div class="sk-sub hint" style="display:block">模拟盘 · 初始 '+st.startCash+' 模拟点 · 佣金 '+st.feeRate*100+'%（最低 '+st.feeMin+'）· 每 '+st.bucketSecs+'s 一跳 · 与站内积分无关</div>'
    +skMarketTabs(st)
    +'<div class="sk-panel">'
    +'<div class="sk-head"><b>'+esc(m.name)+'</b><span class="mono sk-price'+skChgCls(m.chg)+'">'+m.price.toFixed(2)+'</span>'
    +'<span class="mono'+skChgCls(m.chg)+'">'+skChgTxt(m.chg)+'</span>'
    +'<span class="hint">波动 σ '+m.vol.toFixed(2)+'%/跳</span></div>'
    +skChart(m)
    +(canTrade
      ?'<div class="sk-trade">'
        +'<label>股数 <input id="skQty" class="g-code-in" inputmode="numeric" value="'+qty+'"></label>'
        +'<span class="hint">估算金额 <b class="mono">'+est.toFixed(2)+'</b> + 佣金 <b class="mono">'+fee.toFixed(2)+'</b></span>'
        +'<button class="btn primary" data-skact="buy">买入</button>'
        +'<button class="btn" data-skact="sell">卖出</button></div>'
      :'<div class="hint" style="display:block;margin-top:8px">登录通行证并注册后即可交易（模拟点免费送）。</div>')
    +'</div>'
    +'<div class="sk-cols">'+skHoldings(st)+skTop(st)+'</div>'
    +skLearn()
    +'<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-skact="refresh">手动刷新行情</button></div>';
  host.innerHTML=html;
  stocksBind();
}
function stocksBind(){
  Array.prototype.forEach.call(document.querySelectorAll('[data-skstock]'),function(b){
    b.onclick=function(){
      SK.sel=b.getAttribute('data-skstock');
      SK.key=''; stocksRender();      // 立即重绘选中行情（输入态无保留需求）
    };
  });
  var q=document.getElementById('skQty');
  if(q) q.oninput=function(){ SK.qty=parseInt(q.value,10)||1; };
  Array.prototype.forEach.call(document.querySelectorAll('[data-skact]'),function(b){
    var act=b.getAttribute('data-skact');
    b.onclick=function(){
      if(act==='refresh'){ stocksFetch(); return; }
      if(SK.busy) return;
      if(!SK.view||!SK.view.me){ roomStatus('stocksStatus','先登录通行证（注册后送模拟点）',true); return; }
      SK.busy=true;
      apiPost('/api/stocks/trade',{pass:S.PASS.id,sig:S.PASS.sig,stock:SK.sel,n:SK.qty,side:act})
        .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
        .then(function(res){
          SK.busy=false;
          if(!res.ok){ roomStatus('stocksStatus',res.d.error||'交易失败',true); return; }
          roomStatus('stocksStatus',(act==='buy'?'买入':'卖出')+'成功','ok');
          stocksApply(res.d.state);
        })
        .catch(function(){ SK.busy=false; roomStatus('stocksStatus','连不上了，稍后再试',true); });
    };
  });
}
function renderStocks(){
  var p=$('stocksPanel');
  stocksStopPoll(); SK.key='';
  p.innerHTML='<div class="composer-status" id="stocksStatus"></div><div id="stocksGame"><div class="hint" style="display:block;margin:20px 0">行情加载中…</div></div>';
  stocksFetch();
  stocksStartPoll();
}
export { SK, stocksStopPoll, stocksFetch, renderStocks };
