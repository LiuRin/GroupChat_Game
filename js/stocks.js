/* stocks.js — 积分股市前端（2026-11-14 积分股市批：积分直连 + 热度驱动行情 + 做空）
 * 依赖：core.js（$/esc）、store.js（S）、http.js（apiPost 的 403 needRegister 自动弹注册框）、room.js（roomStatus）
 * 约定：
 *  ① **积分直连**：买卖/做空保证金直接走站内积分（顶栏积分药丸同步减少），不再有
 *     独立模拟点；盈利部分过全站收益曲线（收益降速），亏损/佣金不进曲线。
 *  ② 价格每小时收盘一次（服务端确定性因子演化），本视图 10s 轻轮询拉快照，
 *    状态指纹跳过无变化重绘（防重绘打断输入，lianli 同款坑）；
 *  ③ 涨跌颜色按 A 股习惯：涨红跌绿；
 *  ④ 行情图用本地 vendor 的 ECharts 5.5.1，**按需加载**：进本视图才注入 script，
 *    库缺失/加载失败时降级到静态 SVG K 线。不引构建链、不连 CDN。
 *  ⑤ 财报行：服务端下发每只股「近1小时活跃人数 vs 14天同时段基线」（公开财报，
 *    红队评审要求——信息分层靠它才成立）。 */
import { $, esc } from './core.js';
import { S } from './store.js';
import { roomStatus } from './room.js';
import { apiPost } from './http.js';

var SK={view:null,poll:null,key:'',busy:false,sel:'spy',qty:10,
        chart:null,ech:null,mountToken:0};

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
  /* 指纹只认「真的变了」的东西（serverNow 不进指纹，同旧版） */
  var key=JSON.stringify([st.market.map(function(m){ return [m.id,m.price,m.open,m.hist.length,m.act]; }),
    st.me,st.top,st.flop]);
  if(key===SK.key) return;
  SK.key=key;
  stocksRender();
}

/* ---------- 渲染 ---------- */
function skChgCls(chg){ return chg>0?' up':(chg<0?' dn':''); }
function skChgTxt(chg){ return (chg>0?'+':'')+chg.toFixed(2)+'%'; }
/* 行情图：ECharts candlestick。hist 每小时一个真实报价点，聚合成蜡烛：
 * 开=窗口首价、收=窗口末价、高/低=窗口内真实极值。数据全部取自已有序列。 */
var SK_UP='#F0736F', SK_DN='#3FBF7F';
function skBars(m,st){
  var h=m.hist||[]; if(h.length<2) return null;
  var step=Math.max(2,Math.ceil(h.length/60)), bars=[], times=[];
  var spanMs=(st.bucketSecs||3600)*1000*step;
  var last=Math.floor((st.serverNow||Date.now())/spanMs)*spanMs;
  for(var s=0;s<h.length;s+=step){
    var w=h.slice(s,Math.min(s+step,h.length));
    bars.push([w[0],w[w.length-1],Math.min.apply(null,w),Math.max.apply(null,w)]); // ECharts: O,C,L,H
  }
  for(var i=0;i<bars.length;i++){
    var t=new Date(last-(bars.length-1-i)*spanMs);
    times[i]=('0'+t.getHours()).slice(-2)+':'+('0'+t.getMinutes()).slice(-2);
  }
  return {bars:bars,times:times,step:step,spanMs:spanMs};
}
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
function skOption(m,k){
  var reduce=false;
  try{ reduce=window.matchMedia('(prefers-reduced-motion: reduce)').matches; }catch(e){}
  var n=k.bars.length, fmt=function(v){ return (typeof v==='number'?v:0).toFixed(2); };
  var op=(m.open==null?k.bars[0][0]:m.open);
  return {
    animation:!reduce,
    backgroundColor:'transparent',
    textStyle:{color:'#9AA7B8',fontSize:11},
    grid:{left:6,right:8,top:12,bottom:44,containLabel:true},
    tooltip:{
      trigger:'axis', confine:true,
      axisPointer:{type:'cross',lineStyle:{color:'rgba(255,255,255,.35)',width:1}},
      backgroundColor:'#141821',borderColor:'rgba(255,255,255,.16)',borderWidth:1,
      textStyle:{color:'#E6ECF5',fontSize:12},
      formatter:function(ps){
        var p=ps&&ps[0]; if(!p) return '';
        var b=k.bars[p.dataIndex]; if(!b) return '';
        var v=b, up=v[1]>=v[0], pct=v[0]?((v[1]/v[0]-1)*100):0, col=up?SK_UP:SK_DN;
        return '<b>'+esc(k.times[p.dataIndex]||p.axisValue)+'</b><br/>'
          +'开 '+fmt(v[0])+'　收 <b style="color:'+col+'">'+fmt(v[1])+'</b><br/>'
          +'最低 '+fmt(v[2])+'　最高 '+fmt(v[3])+'<br/>'
          +'涨跌 <span style="color:'+col+'">'+(pct>=0?'+':'')+pct.toFixed(2)+'%</span>';
      }
    },
    xAxis:{type:'category',data:k.times,boundaryGap:true,
      axisLine:{lineStyle:{color:'rgba(255,255,255,.14)'}},axisTick:{show:false},
      axisLabel:{color:'#7E93AA',fontSize:10,hideOverlap:true,interval:Math.max(0,Math.floor(n/6)-1)},
      splitLine:{show:false}},
    yAxis:{scale:true,position:'right',splitNumber:4,
      axisLine:{show:false},axisTick:{show:false},
      axisLabel:{color:'#7E93AA',fontSize:10,formatter:fmt},
      splitLine:{lineStyle:{color:'rgba(255,255,255,.06)'}}},
    dataZoom:[
      {type:'inside',xAxisIndex:0,start:0,end:100,
        zoomOnMouseWheel:true,moveOnMouseMove:true,moveOnMouseWheel:false},
      {type:'slider',xAxisIndex:0,start:0,end:100,height:16,bottom:6,
        borderColor:'transparent',backgroundColor:'rgba(255,255,255,.03)',
        fillerColor:'rgba(242,181,68,.14)',
        dataBackground:{lineStyle:{color:'rgba(255,255,255,.2)'},areaStyle:{color:'rgba(255,255,255,.06)'}}}
    ],
    series:[{
      type:'candlestick',data:k.bars,
      itemStyle:{color:SK_UP,color0:SK_DN,borderColor:SK_UP,borderColor0:SK_DN},
      markLine:{symbol:'none',silent:true,
        /* 两条基准线：今开灰虚线 + 现价琥珀虚线（2026-11-16 视觉批），让涨跌色有焦点叙事 */
        label:{fontSize:10,position:'end'},
        lineStyle:{type:'dashed',width:1},
        data:[
          {yAxis:op,label:{formatter:'今开',color:'#8B9AB0'},lineStyle:{color:'rgba(255,255,255,.25)'}},
          {yAxis:m.price,label:{formatter:'现价',color:'#F2B544'},lineStyle:{color:'rgba(242,181,68,.5)'}}
        ]}
    }]
  };
}
/* 库加载失败时的静态兜底（只在异常情况执行） */
function skFallbackSvg(m,k){
  var W=600,H=190,pad=6, op=(m.open==null?k.bars[0][0]:m.open);
  var lo=Math.min.apply(null,k.bars.map(function(b){return b[2];}).concat([op]));
  var hi=Math.max.apply(null,k.bars.map(function(b){return b[3];}).concat([op]));
  if(hi-lo<1e-9) hi=lo+1;
  var y=function(v){ return H-pad-(H-2*pad)*(v-lo)/(hi-lo); };
  var slot=(W-2*pad)/k.bars.length, bw=Math.max(2,Math.min(slot*0.58,14));
  return '<svg viewBox="0 0 '+W+' '+H+'" preserveAspectRatio="none" aria-hidden="true"'
    +' style="width:100%;height:100%;display:block">'
    +k.bars.map(function(b,i){
      var cx=pad+slot*(i+0.5), cls=b[1]>=b[0]?'up':'dn';
      var yo=y(b[0]),yc=y(b[1]),top=Math.min(yo,yc),bh=Math.max(1.6,Math.abs(yc-yo));
      return '<g class="sk-candle '+cls+'"><line x1="'+cx.toFixed(1)+'" y1="'+y(b[3]).toFixed(1)
        +'" x2="'+cx.toFixed(1)+'" y2="'+y(b[2]).toFixed(1)+'"/>'
        +'<rect x="'+(cx-bw/2).toFixed(1)+'" y="'+top.toFixed(1)+'" width="'+bw.toFixed(1)
        +'" height="'+bh.toFixed(1)+'" rx=".8"/></g>';
    }).join('')+'</svg>';
}
function skChartBox(m,st){
  var k=skBars(m,st); if(!k) return '<div class="hint">行情攒够两点才画图</div>';
  var hrs=k.step*(st.bucketSecs||3600)/3600;
  var span=hrs>=1?('每根 '+(Math.round(hrs*10)/10)+' 小时'):('每根 '+Math.round(k.step*(st.bucketSecs||3600)/60)+' 分钟');
  return '<div class="sk-chart-meta"><span class="hint mono">← 较早 · '+span+' · 最新 →</span>'
    +'<button class="btn ghost small" type="button" data-skact="latest">回到最新</button></div>'
    +'<div id="skChart" class="sk-chart"></div>'
    +'<div class="sk-range mono">最高 '
    +Math.max.apply(null,k.bars.map(function(b){return b[3];})).toFixed(2)
    +' · 最低 '+Math.min.apply(null,k.bars.map(function(b){return b[2];})).toFixed(2)+'</div>';
}
function skMountChart(){
  var st=SK.view; if(!st||!$('skChart')) return;
  var m=null;
  for(var i=0;i<st.market.length;i++){ if(st.market[i].id===SK.sel){ m=st.market[i]; break; } }
  if(!m) return;
  var k=skBars(m,st); if(!k) return;
  var tok=SK.mountToken;
  skEnsureEcharts().then(function(ok){
    if(tok!==SK.mountToken || !$('skChart')) return;
    var box=$('skChart');
    if(!ok){ box.innerHTML=skFallbackSvg(m,k); return; }
    if(SK.chart){ try{ SK.chart.dispose(); }catch(e){} SK.chart=null; }
    SK.chart=window.echarts.init(box,null,{renderer:'canvas'});
    SK.chart.setOption(skOption(m,k));
  }).catch(function(){});
}
window.addEventListener('resize',function(){
  if(SK.chart){ try{ SK.chart.resize(); }catch(e){} }
});
function skMarketTabs(st){
  /* 左侧竖排列表：持仓/空单的股挂琥珀点；手机端 CSS 回落为横排滚动 */
  var held={};
  ((st.me&&st.me.holdings)||[]).forEach(function(hd){ held[hd.id]=1; });
  ((st.me&&st.me.shorts)||[]).forEach(function(sd){ held[sd.id]=1; });
  return '<div class="sk-tabs">'+st.market.map(function(m){
    var sel=(SK.sel===m.id)?' sel':'';
    return '<button type="button" class="sk-tab'+sel+skChgCls(m.chg)+'" data-skstock="'+m.id+'" title="'
      +(m.random?'无基本面 · 纯随机波动':'近1小时活跃 '+m.act+' 人 · 基线 '+(Math.round(m.base*10)/10))+'">'
      +(held[m.id]?'<span class="dot" title="有持仓/空单"></span>':'')
      +'<b>'+esc(m.name)+'</b>'
      +'<span class="sk-p"><span class="mono">'+m.price.toFixed(2)+'</span>'
      +'<span class="mono">'+skChgTxt(m.chg)+'</span></span></button>';
  }).join('')+'</div>';
}
/* 财报行（公开财报，红队评审要求）：异动=活跃人数远超同时段基线。
   act = 实时滚动 60 分钟（展示口径）；actClosed = 上一次收盘计入价格信号的人数
   （价格口径，收盘只认已走完的小时，2026-11-19）。老服务端不下发时自动省略。 */
function skReport(m){
  if(m.random) return '<span class="hint">无基本面 · 纯随机波动（练习/对照盘）</span>';
  var hot=m.act>=Math.max(3,m.base*2);
  var evt=(m.evt&&m.evtName)?'<b class="up"> 役满异动：'+esc(m.evtName)+'</b>':'';
  var closed=(typeof m.actClosed==='number')?' · 上次收盘 <b class="mono">'+m.actClosed+'</b> 人':'';
  return '<span class="hint">财报：近1小时活跃 <b class="mono">'+m.act+'</b> 人 · 14天基线 '
    +'<span class="mono">'+(Math.round(m.base*10)/10)+'</span>'+closed
    +(hot?'<b class="up"> 异动</b>':'')+evt+'</span>';
}
function skAcct(st){
  /* 账户条：独立整行（2026-11-14 用户实测反馈），有仓位时加冻结保证金一项 */
  var me=st.me;
  if(!me) return '';
  var retCls=me.realized>0?'up':(me.realized<0?'dn':'');
  var frozen=(me.shorts||[]).reduce(function(a,s){ return a+s.margin; },0);
  return '<div class="sk-acct">'
    +'<div><span class="sk-k">积分余额</span><b class="mono">'+me.pts.toFixed(2)+'</b></div>'
    +'<div><span class="sk-k">总资产</span><b class="mono">'+me.total.toFixed(2)+'</b></div>'
    +'<div><span class="sk-k">已实现</span><b class="mono '+retCls+'">'+(me.realized>0?'+':'')+me.realized.toFixed(2)+'</b></div>'
    +(frozen>0?'<div><span class="sk-k">冻结保证金</span><b class="mono">'+frozen.toFixed(2)+'</b></div>':'')
    +'<div><span class="sk-k">交易笔数</span><b class="mono">'+me.trades+'</b></div></div>';
}
function skHoldTable(st){
  /* 持仓：固定整行 */
  var me=st.me;
  if(!me) return '<div class="hint" style="display:block;margin:8px 0">绑定通行证后即可用<b>站内积分</b>交易，无需开户费。</div>';
  var rows=me.holdings.map(function(hd){
    var cls=hd.pl>0?'up':(hd.pl<0?'dn':'');
    return '<tr><td>'+esc(hd.name)+'</td><td class="mono">'+hd.shares+'</td>'
      +'<td class="mono">'+hd.cost.toFixed(2)+'</td><td class="mono">'+hd.price.toFixed(2)+'</td>'
      +'<td class="mono '+cls+'">'+(hd.pl>0?'+':'')+hd.pl.toFixed(2)+'</td></tr>';
  }).join('');
  return '<div class="sk-tlabel">持仓</div>'
    +(me.holdings.length
      ?'<table class="sk-hold"><tr><th>股票</th><th>股数</th><th>成本</th><th>现价</th><th>浮盈亏</th></tr>'+rows+'</table>'
      :'<div class="hint" style="display:block;margin:0 0 4px">空仓中。选一只股票，用积分练一手。</div>');
}
function skShortTable(st){
  /* 空单：固定整行，无空单整块隐藏 */
  var me=st.me;
  if(!me||!me.shorts||!me.shorts.length) return '';
  var frozen=me.shorts.reduce(function(a,s){ return a+s.margin; },0);
  var srows=me.shorts.map(function(sd){
    var cls=sd.pl>0?'up':(sd.pl<0?'dn':'');
    return '<tr><td>'+esc(sd.name)+'</td><td class="mono">'+sd.n+'</td>'
      +'<td class="mono">'+sd.p0.toFixed(2)+'</td><td class="mono">'+sd.price.toFixed(2)+'</td>'
      +'<td class="mono '+cls+'">'+(sd.pl>0?'+':'')+sd.pl.toFixed(2)+'</td>'
      +'<td class="mono">'+sd.margin.toFixed(2)+'</td></tr>';
  }).join('');
  return '<div class="sk-tlabel">空单 <span class="hint">冻结保证金合计 '+frozen.toFixed(2)+'</span></div>'
    +'<table class="sk-hold"><tr><th>股票</th><th>股数</th><th>开空价</th><th>现价</th><th>浮盈亏</th><th>冻结保证金</th></tr>'+srows+'</table>';
}
function skRankBlock(title, rows, emptyTxt){
  /* 排行=股市净盈亏（已实现+浮动），与积分余额脱钩；百分比=净盈亏/累计投入本金 */
  return '<div class="sk-top"><div class="tbl-log-h">'+title+'</div>'
    +(rows.length?rows.map(function(r,i){
      var cls=r.net>0?'up':(r.net<0?'dn':'');
      var pct=(r.pct==null)?'—':((r.pct>0?'+':'')+r.pct.toFixed(2)+'%');
      var pcls=(r.pct==null)?'':(r.pct>0?'up':(r.pct<0?'dn':''));
      return '<div class="d-item"><b>'+(i+1)+'. '+esc(r.name)+'</b>'
        +'<span class="mono '+cls+'">'+(r.net>0?'+':'')+r.net.toFixed(2)+'</span>'
        +'<span class="mono '+pcls+'">'+pct+'</span></div>';
    }).join(''):'<div class="empty">'+emptyTxt+'</div>')+'</div>';
}
function skTop(st){
  /* 2026-11-19 用户要求：赚爆榜旁边补亏爆榜（只收净亏 <0，最亏在前） */
  return '<div class="sk-ranks">'
    +skRankBlock('赚爆榜 · 股市净盈亏（已实现+浮动）', st.top, '还没有人上榜，第一名虚位以待。')
    +skRankBlock('亏爆榜 · 股市净盈亏（已实现+浮动）', st.flop||[], '暂时没人亏钱，全员股神。')
    +'</div>';
}
/* 金融学习卡：积分股市版——热度基本面/做空/爆仓/收益曲线 */
function skLearn(st){
  var cards=[
    ['你买的是「人气」','每只股=群里一个游戏，股价跟着真实游玩热度走：异常火爆会推高，撞上负面波动就是暴跌。财报行就是公开数据：近1小时活跃人数 vs 14天同时段基线。','异动有滞后（每小时收盘一次）：盯战报、预判牌局的人有优势，看到涨再追就是接盘。'],
    ['组织一场牌局=内幕消息','你知道今晚八点有麻将局，就等于提前持有下个收盘的利好——这是靠社交赚的信息优势，人人看得懂也追得上。','热度会被基线消化：连着几周周五麻将夜，第五个周五就不涨了。周期性机会只有头几波。'],
    ['做空：跌了也能赚','开空冻结等额保证金，跌多少赚多少（最多一倍本金）；涨到开仓价 2 倍直接强平、保证金归零——无追债，亏损封顶。','做空不是保险：同样吃波动，暴涨照样爆仓。双向都有戏剧性。'],
    ['盈利走全站收益曲线','卖出/平空的正盈利与游戏胜场共用同一条每日收益递减曲线——今天游戏打得多，股市盈利就打折。亏损不进曲线。','这是防「股市印钞」的护栏：收益封顶，但永远还有得拿。'],
    ['短期是赌，长期看人气','异常热度给微弱的顺风+放大的波动；长期人气抬升「锚」，常驻热门的游戏慢牛。单次涨跌依然是抛硬币。','别用算术平均看收益：+50% 再 −50% 实际亏 25%。单次全是赌，优势靠重复博弈兑现。'],
    ['损失厌恶与处置效应','亏 100 的痛 ≈ 赚 100 的爽的 2 倍（卡尼曼）。于是人们砍掉冠军、死扛垃圾（处置效应）。','对策是规则代替感觉：买入前写好「什么情况卖」，少看盘。'],
  ];
  return '<details class="sk-learn"><summary>📘 积分股市怎么玩（热度基本面 / 做空 / 收益曲线）</summary>'
    +'<div class="sk-cards">'+cards.map(function(c){
      return '<div class="sk-card"><b>'+c[0]+'</b><p>'+c[1]+'</p><p class="sk-warn">⚠ '+c[2]+'</p></div>';
    }).join('')+'</div>'
    +'<div class="hint" style="display:block;margin-top:6px">用站内积分直接交易；每小时收盘一次、涨跌停 ±'+(st.cap*100).toFixed(0)+'%/小时；上线首日基线还没长出来，行情偏热属正常（两天后基线追平）。波动画像不是投资建议，积分也不是真钱。</div></details>';
}
function stocksRender(){
  var st=SK.view, p=$('stocksPanel');
  if(!st||!p) return;
  if(SK.chart){ try{ SK.chart.dispose(); }catch(e){} SK.chart=null; }
  SK.mountToken++;
  var host=$('stocksGame');
  var m=null;
  for(var i=0;i<st.market.length;i++){ if(st.market[i].id===SK.sel){ m=st.market[i]; break; } }
  if(!m){ m=st.market[0]; SK.sel=m.id; }
  var canTrade=!!(st.me);
  var qty=Math.max(1,parseInt(SK.qty,10)||1);
  var est=Math.round(qty*m.price*100)/100;
  var fee=Math.max(st.feeMin,Math.round(est*st.feeRate*100)/100);
  var html='<div class="section-title">积分股市 · 群友交易所</div>'
    +'<div class="sk-sub hint" style="display:block">股价跟着游玩热度走 · 用站内积分直接交易 · 佣金 '+st.feeRate*100+'%（最低 '+st.feeMin+' 分）· 每小时收盘 · 涨跌停 ±'+(st.cap*100).toFixed(0)+'%/小时 · 盈利走全站收益曲线</div>'
    +'<div class="sk-layout">'
    +'<aside class="sk-side">'+skMarketTabs(st)+'</aside>'
    +'<div class="sk-main">'
    +'<div class="sk-panel">'
    +'<div class="sk-head"><b>'+esc(m.name)+'</b><span class="mono sk-price'+skChgCls(m.chg)+'">'+m.price.toFixed(2)+'</span>'
    +'<span class="mono'+skChgCls(m.chg)+'">'+skChgTxt(m.chg)+'</span>'
    +skReport(m)+'</div>'
    +skChartBox(m,st)
    +(canTrade
      ?'<div class="sk-trade">'
        +'<label>股数 <input id="skQty" class="g-code-in" inputmode="numeric" value="'+qty+'"></label>'
        +'<span class="hint">估算金额 <b class="mono">'+est.toFixed(2)+'</b> + 佣金 <b class="mono">'+fee.toFixed(2)+'</b></span>'
        +'<button class="btn primary" data-skact="buy">买入</button>'
        +'<button class="btn" data-skact="sell">卖出</button>'
        +'<button class="btn" data-skact="short">开空</button>'
        +'<button class="btn" data-skact="cover">平空</button></div>'
      :'<div class="hint" style="display:block;margin-top:8px">当前通行证还没绑定账号——<b>起名字 ≠ 注册</b>。绑定后即可用站内积分交易，积分与图鉴跨设备不丢。<button class="btn small primary" data-skact="auth" style="margin-left:6px">登录 / 注册</button></div>')
    +'</div>'
    +skAcct(st)
    +skHoldTable(st)
    +skShortTable(st)
    +skLearn(st)
    +skTop(st)
    +'<div class="g-actions" style="justify-content:flex-start"><button class="btn ghost small" data-skact="refresh">手动刷新行情</button></div>'
    +'</div></div>';
  host.innerHTML=html;
  stocksBind();
  skMountChart();
}
function stocksBind(){
  Array.prototype.forEach.call(document.querySelectorAll('[data-skstock]'),function(b){
    b.onclick=function(){
      SK.sel=b.getAttribute('data-skstock');
      SK.key=''; stocksRender();
    };
  });
  var q=document.getElementById('skQty');
  if(q) q.oninput=function(){ SK.qty=parseInt(q.value,10)||1; };
  Array.prototype.forEach.call(document.querySelectorAll('[data-skact]'),function(b){
    var act=b.getAttribute('data-skact');
    b.onclick=function(){
      if(act==='refresh'){ stocksFetch(); return; }
      if(act==='auth'){
        /* 复用顶栏的登录/注册弹层（boot.js 的 openPassModal 绑在 #authChip 上，
           模块内部函数不引——boot.js 是公共冲突面， stocks 不 import 它） */
        var chip=document.getElementById('authChip');
        if(chip){ chip.click(); }
        else { roomStatus('stocksStatus','请点右上角的「游客 · 登录」绑定账号',true); }
        return;
      }
      if(act==='latest'){
        if(SK.chart){
          var dz=(SK.chart.getOption().dataZoom||[])[0]||{start:0,end:100};
          var span=Math.max(10,(dz.end==null?100:dz.end)-(dz.start==null?0:dz.start));
          SK.chart.dispatchAction({type:'dataZoom',start:Math.max(0,100-span),end:100});
        }
        return;
      }
      if(SK.busy) return;
      if(!SK.view||!SK.view.me){ roomStatus('stocksStatus','先登录通行证（注册后用积分交易）',true); return; }
      SK.busy=true;
      apiPost('/api/stocks/trade',{pass:S.PASS.id,sig:S.PASS.sig,stock:SK.sel,n:SK.qty,side:act})
        .then(function(r){ return r.json().then(function(d){ return {ok:r.ok,d:d}; }); })
        .then(function(res){
          SK.busy=false;
          if(!res.ok){ roomStatus('stocksStatus',res.d.error||'交易失败',true); return; }
          var word={buy:'买入',sell:'卖出',short:'开空',cover:'平空'}[act]||act;
          roomStatus('stocksStatus',word+'成功','ok');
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
