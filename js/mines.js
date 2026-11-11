/* mines.js — 扫雷前端（前端拆分步 5 第三个游戏）
 * 从 boot.js 逐字迁出（2026-11-06）：会话/恢复/三难度/棋盘渲染/点击/长插旗/榜单。
 * 依赖：core.js（$/esc）、store.js（S）、room.js（roomStatus/loadLeaderboard/ptsSet）、solo.js（soloPost） */
/* 本文件最容易踩的坑：
   ① 单人局没有房间轮询：服务端只在每次 POST 的响应里回权威状态，前端不主动拉。
   ② 雷图 / 已开格 / 计时都在服务端 SESSIONS[token]（TTL 30 分钟）；本地存的只是显示快照，
      两边对不上时一律以服务端回包为准。插旗纯前端，服务端不认。 */
import { $, esc, toast } from './core.js';
import { S } from './store.js';
import { roomStatus, loadLeaderboard, ptsSet } from './room.js';
import { soloPost } from './solo.js';

/* ---- mines ---- */
// tok 是服务端那一局的句柄（唯一的权威凭据）；flags/left 是纯显示用的本地状态（服务端不认旗）；
// t0 是首击的本地时刻，只喂左上角表针，真成绩由服务端从首击算；done 是终局闩，挡住终局后的补点。
var MN={tok:null,cols:9,rows:9,n:10,diff:'beg',flag:false,flags:{},left:0,t0:0,timer:null,done:true,opened:[],tr:false,view:'comfort'};
/* 隐藏口令只解锁本机皮肤，不写局内快照 */
var MN_EGG_KEY='gq-mines-retro', MN_EGG_CODE='uuddbaba';
var MN_EGG={input:'',at:0,skin:'',touch:null};
try{ MN_EGG.skin=localStorage.getItem(MN_EGG_KEY)||''; }catch(e){}
function mnEggReset(){
  MN_EGG.input=''; MN_EGG.at=0;
  $('mnEggPad').hidden=true;
}
function mnEggSkin(){
  var on=MN_EGG.skin==='on';
  $('minesStage').classList.toggle('mn-retro',on);
  var b=$('mnSkin');
  b.hidden=!MN_EGG.skin;
  b.textContent=on?'红白机 · 已启用':'红白机 · 点击换肤';
  b.setAttribute('aria-pressed',String(on));
  mnFit();
}
function mnEggFeed(key){
  var now=Date.now();
  if(now-MN_EGG.at>4000) MN_EGG.input='';
  MN_EGG.at=now;
  MN_EGG.input+=key;
  while(MN_EGG.input&&MN_EGG_CODE.indexOf(MN_EGG.input)!==0) MN_EGG.input=MN_EGG.input.slice(1);
  $('mnEggPad').hidden=MN_EGG.input.length<4;
  if(MN_EGG.input!==MN_EGG_CODE) return;
  mnEggReset();
  MN_EGG.skin='on';
  try{ localStorage.setItem(MN_EGG_KEY,'on'); }catch(e){}
  mnEggSkin();
  $('mnEggSignal').hidden=false;
  var g=$('mnGrid');
  if(g&&!mnReduce()){
    g.classList.remove('mn-secret-flash');
    void g.offsetWidth;
    g.classList.add('mn-secret-flash');
  }
  toast('你知道得太多了 · <b>红白机皮肤已解锁</b>');
}
document.addEventListener('keydown',function(e){
  if(S.view!=='mines'||e.repeat||e.ctrlKey||e.altKey||e.metaKey||e.isComposing) return;
  if(e.target.closest('input,textarea,select,[contenteditable]')) return;
  if(e.target.closest('[data-egg]')&&(e.key==='Enter'||e.key===' ')) return;
  var key={ArrowUp:'u',ArrowDown:'d',b:'b',a:'a'}[e.key.length===1?e.key.toLowerCase():e.key];
  if(!key){ if(e.key!=='Shift'&&e.key!=='Tab') mnEggReset(); return; }
  mnEggFeed(key);
  if(key==='u'||key==='d') e.preventDefault();
});
function mnEggBind(){
  mnEggReset();
  mnEggSkin();
  $('mnSkin').onclick=function(){
    MN_EGG.skin=MN_EGG.skin==='on'?'off':'on';
    try{ localStorage.setItem(MN_EGG_KEY,MN_EGG.skin); }catch(e){}
    mnEggSkin();
  };
  function press(e){
    var b=e.target.closest('[data-egg]');
    if(b) mnEggFeed(b.getAttribute('data-egg'));
  }
  $('mnEggPad').onpointerup=function(e){ if(e.button===0) press(e); };
  $('mnEggPad').onclick=function(e){ if(e.detail===0) press(e); };
  var title=$('mnSecret');
  title.onpointerdown=function(e){
    if(e.pointerType!=='touch'&&e.pointerType!=='pen') return;
    MN_EGG.touch={x:e.clientX,y:e.clientY};
    title.setPointerCapture(e.pointerId);
  };
  title.onpointerup=function(e){
    var start=MN_EGG.touch; MN_EGG.touch=null;
    if(!start) return;
    var dx=e.clientX-start.x, dy=e.clientY-start.y;
    if(Math.abs(dy)>=20&&Math.abs(dy)>Math.abs(dx)) mnEggFeed(dy<0?'u':'d');
  };
  title.onpointercancel=function(){ MN_EGG.touch=null; mnEggReset(); };
}
/* ---- 视觉波前调度（2026-11-11）----
   服务端一次回包就给全部 d.cells：权威数据（MN.opened / mnSave）必须立刻全量写，
   显示才按与落点的距离分环「释放」。任何重建棋盘前先 mnFxClear()，gen 递增后
   旧波前回调直接作废，不会改到新棋盘上（竖排翻转重建也走这条路）。 */
var MN_FX={q:[],gen:0};
function mnFxClear(){ MN_FX.q.forEach(clearTimeout); MN_FX.q=[]; MN_FX.gen++; }
function mnFxAt(fn,ms){ MN_FX.q.push(setTimeout(fn,ms)); }
function mnReduce(){
  return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
}
/* 上一波没播完又点了新格：把仍在 mn-wave 的格子快进补完，避免两波叠着改同一批节点 */
function mnFxFlush(){
  MN_FX.q.forEach(clearTimeout); MN_FX.q=[];
  var g=$('mnGrid'); if(!g) return;
  Array.prototype.forEach.call(g.querySelectorAll('.mn-cell.mn-wave'),function(el){
    el.classList.remove('mn-wave'); el.classList.add('fx-open');
  });
}
/* 当前难度按钮高亮（原来三个按钮长得一样，看不出在打哪档） */
function mnDiffActive(d){
  var w=$('mnDiff'); if(!w) return;
  Array.prototype.forEach.call(w.querySelectorAll('[data-d]'),function(b){
    b.classList.toggle('on',b.getAttribute('data-d')===d);
  });
}
/* 掉线恢复：tok/已开格/旗全部落 localStorage——手机切后台页面被回收后，
   回到扫雷页能接回原局（服务端 SESSIONS TTL 30 分钟内都认这个 token） */
// 这份快照只为「重画」，不参与判卷：翻格结果永远以服务端 click 回包为准。
function mnSave(){
  try{ localStorage.setItem('gq-mines-live',JSON.stringify({
    tok:MN.tok,cols:MN.cols,rows:MN.rows,n:MN.n,diff:MN.diff,left:MN.left,
    flags:MN.flags,t0:MN.t0,opened:MN.opened
  })); }catch(e){}
}
function mnClear(){ try{ localStorage.removeItem('gq-mines-live'); }catch(e){} }
/* ---- 手机竖屏观局双模式（2026-11-11 拍板方案②）----
   414 宽屏里「16 列整盘同屏（≈19px/格）」和「指尖可点（40px/格）」数学上二选一。
   中/高级默认「舒适」40px，靠 .mn-grid 原生横滚；「总览」一键回小格看全局。
   初级 9×9 本来就 36px 且不溢出、桌面/横屏也不参与 —— 这两处体验零变化。
   偏好单独存 gq-mines-view（不进局内快照），切模式不重开局、不丢已开格与旗。 */
var MN_COMFORT_PX=40, MN_OVERVIEW_MIN=16, MN_VIEW_KEY='gq-mines-view';
try{ if(localStorage.getItem(MN_VIEW_KEY)==='overview') MN.view='overview'; }catch(e){}
function mnAvail(){
  var st=$('minesStage');
  var w=st?st.clientWidth:0;
  return w||Math.max(240,Math.min(innerWidth-40,1150));
}
function mnRawPx(cols){ return Math.floor((mnAvail()-(cols-1)*2)/cols); }
function mnBaseLo(diff){ return diff==='beg'?32:(diff==='inter'?30:28); }
function mnIsPhonePortrait(){ return innerWidth<innerHeight&&innerWidth<=760; }
function mnBoardW(px,cols){ return cols*px+(cols-1)*2; }
/* 只有「按舒适格径会横向溢出」的手机竖屏中/高级才显示切换栏。
   注意 mnUseVertical 只依赖 mnBaseLo，不能依赖 mnLo —— 否则和这里互相递归。 */
function mnViewNeed(){
  if(MN.diff==='beg'||!mnIsPhonePortrait()) return false;
  var cols=mnUseVertical()?MN.rows:MN.cols;
  return mnBoardW(MN_COMFORT_PX,cols)>mnAvail();
}
function mnLo(diff,vertical){
  if(mnViewNeed()) return MN.view==='overview'?MN_OVERVIEW_MIN:MN_COMFORT_PX;
  if(vertical) return 20;   // 非双模式场景（平板竖屏/横屏）沿用原竖排下限
  return mnBaseLo(diff);
}
function mnHi(diff){
  var base=diff==='beg'?46:(diff==='inter'?38:32);
  // 大屏（高也够）再放大一档，短屏保持不变以免棋盘高过首屏
  return (innerWidth>=1600&&innerHeight>=900)?Math.round(base*1.18):base;
}
/* 方向自适应：只在「宽>高」的棋盘上考虑竖排（正方形棋盘转了白转）；
   横屏/桌面永远横排（PC 体验零变化）；竖屏且横排连下限格径都放不下（必然横向溢出滚动）才转 */
function mnUseVertical(){
  if(MN.cols<=MN.rows) return false;
  if(innerWidth>=innerHeight) return false;
  return mnRawPx(MN.cols)<mnBaseLo(MN.diff);
}
function mnCellPx(vertical){
  var cols=vertical?MN.rows:MN.cols;
  return Math.max(mnLo(MN.diff,vertical),Math.min(mnHi(MN.diff),mnRawPx(cols)));
}
function mnFit(){
  var g=$('mnGrid'); if(!g) return;
  var n=mnCellPx(MN.tr), px=n+'px';
  var cols=MN.tr?MN.rows:MN.cols;
  g.style.setProperty('--mncell',px);
  g.style.gridTemplateColumns='repeat('+cols+','+px+')';
  // 原来拿 '40px' 做乘法算出 NaN，--mnfs 一直是无效值；数字改回随格径缩放
  g.style.setProperty('--mnfs',Math.max(12,Math.min(20,Math.round(n*0.42)))+'px');
}
/* 切换栏：只在需要时出现；终局棋盘带 ✱ / 结算卡，重建会丢，所以终局隐藏 */
function mnViewBarSync(){
  var bar=$('mnViewBar'); if(!bar) return;
  var on=mnViewNeed()&&!MN.done;
  bar.classList.toggle('on',on);
  if(!on) return;
  Array.prototype.forEach.call($('mnView').querySelectorAll('[data-v]'),function(b){
    b.classList.toggle('on',b.getAttribute('data-v')===MN.view);
  });
  $('mnViewHint').textContent=MN.view==='comfort'
    ?'40px · 棋盘可左右滑动':'整盘同屏 · 小格只宜看位置';
}
/* 切模式：重建棋盘 + 涂回快照（已开格/旗/计时都在 MN 里，局不会断）。
   横向按「看到第几列」等比例换算，纵向保持原来的页面位置，切回来不迷路。 */
function mnSetView(v){
  if(!mnViewNeed()||MN.done||v===MN.view) return;
  var g=$('mnGrid'), a=null;
  if(g){
    var max=g.scrollWidth-g.clientWidth;
    a={r:max>0?g.scrollLeft/max:0,y:window.scrollY};
  }
  MN.view=v;
  try{ localStorage.setItem(MN_VIEW_KEY,v); }catch(e){}
  mnBuildStage();
  mnPaintLive();
  if(a){
    var g2=$('mnGrid');
    if(g2) g2.scrollLeft=Math.round(a.r*(g2.scrollWidth-g2.clientWidth));
    window.scrollTo(0,a.y);
  }
}
/* I-01b：手机端地址栏收展只变高度，别跟着重算引起回流跳动——resize 只认宽度变化。
   宽度变化可能跨过横/竖排分界：只调格径会让格子跟 grid 列数错位，方向翻转要整块重建
   再把快照涂回；终局棋盘不重建（重建会丢 ✱ 标记和「再来一局」按钮），翻着就翻着吧 */
var _mnLastW=0;
window.addEventListener('resize',function(){
  if(innerWidth!==_mnLastW){
    _mnLastW=innerWidth;
    if($('mnGrid')&&MN.tok&&!MN.done){
      var tr=mnUseVertical();
      if(tr!==MN.tr){ MN.tr=tr; mnBuildStage(); mnPaintLive(); return; }
    }
    mnFit();
    // 竖屏↔横屏/平板会跨过「是否需要切换栏」的阈值，方向没变也要跟着显隐
    mnViewBarSync();
  }
});
// 进本视图的唯一入口（boot.js showView 调）：先恢复旧局，没有可恢复的才开新局（A-38：
// 原来无条件 new，快照必被覆盖）；三个难度的榜单各自拉一次。
function renderMines(){
  $('minesPanel').innerHTML='<div class="mn-title"><div class="section-title" id="mnSecret">扫雷</div>'
    +'<button class="btn small" id="mnSkin" aria-pressed="false" hidden></button></div>'
    +'<p class="section-sub">经典规则：数字 = 周围 8 格的雷数，把所有没雷的格子翻开就赢。雷图和计时都在服务器上，首击必安全。长按（或先点「插旗模式」）标雷，桌面可右键。</p>'
    +'<div class="solo-diff" id="mnDiff">'
    +'<button class="btn" data-d="beg">初级 9×9 · 10 雷</button>'
    +'<button class="btn" data-d="inter">中级 16×16 · 40 雷</button>'
    +'<button class="btn" data-d="exp">高级 30×16 · 99 雷</button>'
    +'</div>'
    +'<div class="mn-egg-pad" id="mnEggPad" hidden><span>PLAYER 1</span>'
    +'<button type="button" data-egg="b" aria-label="秘籍 B">B</button>'
    +'<button type="button" data-egg="a" aria-label="秘籍 A">A</button></div>'
    +'<div class="mn-egg-signal" id="mnEggSignal" role="status" hidden><span>SECRET FOUND</span>你知道得太多了</div>'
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
  mnEggBind();
  minesRestore();          // 先接旧局（有快照就别开新局,A-38:原来必被 auto-new 覆盖）
  if(!MN.tok) minesNew('beg');
  minesLb();
}
/* 掉线/页面被回收后接回原局：本地存的已开格+旗重绘，token 服务端 30 分钟内仍认 */
// 只按快照重画，不向服务端要状态（扫雷没有 state 接口）；真实局仍在服务端，下一次 click 自会纠偏。
function minesRestore(){
  var live=null;
  try{ live=JSON.parse(localStorage.getItem('gq-mines-live')||'null'); }catch(e){}
  if(!live||!live.tok||!live.opened||!live.opened.length) return;
  MN.tok=live.tok; MN.cols=live.cols; MN.rows=live.rows; MN.n=live.n; MN.diff=live.diff;
  MN.left=live.left; MN.flags=live.flags||{}; MN.t0=live.t0||0;
  MN.opened=live.opened; MN.done=false; MN.flag=false;
  mnDiffActive(MN.diff);
  mnBuildStage();
  mnPaintLive();
  minesMsg('已接回上一局（服务端 30 分钟内的局都认）');
}
/* 把本地快照（已开格+旗）涂回棋盘：断线恢复和转置重建共用。
   涂之前 mnBuildStage 必须已经跑过（网格得先存在），方向也要此时才定得下来 */
function mnPaintLive(){
  MN.opened.forEach(function(c){
    var el2=mnCell(c.x,c.y,'open',c.n>0?c.n:'');
    if(el2&&c.n>0) el2.classList.add('n'+c.n);
  });
  Object.keys(MN.flags).forEach(function(k){
    var p=k.split(',');
    var el2=mnCellEl(+p[0],+p[1]);
    if(el2&&!el2.classList.contains('open')) el2.classList.add('flag');
  });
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
// 开新局：先停表清旗，只有拿到服务端 token 才建棋盘；请求失败保持原画面，不把旧局状态改坏。
function minesNew(diff){
  mnFxClear();
  MN.diff=diff; MN.done=true; MN.flag=false; MN.opened=[];
  if(MN.timer){ clearInterval(MN.timer); MN.timer=null; }
  mnDiffActive(diff);
  soloPost('/api/mines/new',{diff:diff},function(err,d){
    if(err){ minesMsg(err,true); return; }
    MN.tok=d.token; MN.cols=d.cols; MN.rows=d.rows; MN.n=d.mines;
    MN.flags={}; MN.done=false; MN.t0=0; MN.left=d.mines;
    mnBuildStage();
    mnSave();
  });
}
/* 棋盘 DOM 构建与事件绑定：开新局和断线恢复共用，全部以 MN 当前状态为准 */
// 每次整块重建棋盘：监听挂在新节点上，随旧节点一起丢弃，不需要手动解绑。
function mnBuildStage(){
  mnFxClear();   /* 重建棋盘前作废在途波前（含竖排翻转 rebuild） */
  // 进场先定方向（读的是 minesStage 此刻的宽度）：竖排 = 视觉转置，视觉列数取逻辑行数
  MN.tr=mnUseVertical();
  var cellPx=mnCellPx(MN.tr)+'px';
  var dispCols=MN.tr?MN.rows:MN.cols;
  var clk=MN.t0?((Date.now()-MN.t0)/1000).toFixed(1)+'s':'READY';
  var g='<div class="mn-top">'
    +'<div class="solo-head"><span class="tag">'+DIFF_CN[MN.diff]+' · 剩 <span id="mnLeft">'+MN.left+'</span> 雷 · <span id="mnClock">'+clk+'</span></span>'
    +'<button class="btn small" id="mnFlag">'+(MN.flag?'插旗中（点击还原）':'插旗模式')+'</button></div>'
    +'<div class="mn-viewbar" id="mnViewBar"><span class="mn-viewhint" id="mnViewHint"></span>'
    +'<div class="mn-view" id="mnView">'
    +'<button class="btn small" data-v="comfort">舒适</button>'
    +'<button class="btn small" data-v="overview">总览</button>'
    +'</div></div></div>'
    +'<div class="mn-grid" id="mnGrid" style="--mncell:'+cellPx+';grid-template-columns:repeat('+dispCols+','+cellPx+')">';
  // 生成顺序必须跟 mnCellEl 的下标公式配对：横排先 y 后 x（下标 y*cols+x），
  // 竖排（视觉行=逻辑 x）先 x 后 y（下标 x*rows+y）
  if(MN.tr){
    for(var x=0;x<MN.cols;x++) for(var y=0;y<MN.rows;y++)
      g+='<button class="mn-cell" data-x="'+x+'" data-y="'+y+'"><span class="mn-n"></span></button>';
  }else{
    for(var y=0;y<MN.rows;y++) for(var x=0;x<MN.cols;x++)
      g+='<button class="mn-cell" data-x="'+x+'" data-y="'+y+'"><span class="mn-n"></span></button>';
  }
  g+='</div><div class="composer-status" id="minesStatus"></div>';
  var stage=$('minesStage');
  stage.innerHTML=g;
  mnFit();
  $('mnView').onclick=function(e){
    var b=e.target.closest('[data-v]');
    if(b) mnSetView(b.getAttribute('data-v'));
  };
  mnViewBarSync();
  /* 插旗模式原本只有按钮文案变化，棋盘上零提示（ML-10）：按钮 + 棋盘外框一起给态 */
  var fb=$('mnFlag');
  fb.onclick=function(){
    MN.flag=!MN.flag;
    this.textContent=MN.flag?'插旗中（点击还原）':'插旗模式';
    this.classList.toggle('on',MN.flag);
    stage.classList.toggle('flag-mode',MN.flag);
  };
  fb.classList.toggle('on',MN.flag);
  stage.classList.toggle('flag-mode',MN.flag);
  $('mnGrid').addEventListener('animationend',function(e){
    if(e.animationName==='mnSecretFlash') this.classList.remove('mn-secret-flash');
  });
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
    // 长按刚插完旗：拦掉合成 click，防止把刚标的旗又翻开。
    // A-37：preventDefault 必须限定在刚长按的那格（lpEl）——原来拦全屏，
    // 「长按 A 插旗 → 800ms 内点隔壁 B」被静默吞掉（I-01d 修复引入的回归）
    var el=e.target.closest('.mn-cell');
    if(MN.lpAt&&Date.now()-MN.lpAt<800&&el&&el===MN.lpEl){ if(e.cancelable) e.preventDefault(); }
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
/* 翻格：cells 是服务端权威回包，调用方已把 MN.opened / mnSave 全量写完。
   这里只管「什么时候让哪一格看起来翻开」：先同步给所有格子挂 open + mn-wave
   （open 挡重复点，mn-wave 锁住方块和数字），再按圆形距离逐环换成 fx-open 播消散。
   返回整波时长——通关光波要等它播完再起，免得两种波在棋盘上打架。 */
function mnRevealWave(cells,ox,oy){
  if(!$('mnGrid')||!cells||!cells.length) return 0;
  var gen=MN_FX.gen;
  cells.forEach(function(c){
    var el=mnCellEl(c.x,c.y); if(!el) return;
    el.classList.remove('flag','fx-flag');   // 连片翻到插过旗的格：旗撤掉，否则 ::before 被 flag 规则盖回来
    el.classList.add('open','mn-wave');
    var nEl=el.querySelector('.mn-n'); if(nEl) nEl.textContent=c.n>0?c.n:'';
    if(c.n>0) el.classList.add('n'+c.n);
  });
  function release(c){
    if(gen!==MN_FX.gen) return;
    var el=mnCellEl(c.x,c.y); if(!el) return;
    el.classList.remove('mn-wave'); el.classList.add('fx-open');
  }
  if(mnReduce()){ cells.forEach(release); return 0; }
  var rings={};
  cells.forEach(function(c){
    var r=Math.round(Math.hypot(c.x-ox,c.y-oy));
    (rings[r]=rings[r]||[]).push(c);
  });
  var ds=Object.keys(rings).map(Number).sort(function(a,b){return a-b;});
  ds.forEach(function(d,i){ mnFxAt(function(){ rings[d].forEach(release); }, i*58); });
  return ds.length*58+480;
}
/* 踩雷：落点立刻炸，其余雷按距离逐颗亮；MN.flags 里不在 d.mines 的标 ✕（ML-08） */
function mnBoomWave(mines,ox,oy){
  var g=$('mnGrid'); if(!g) return;
  var gen=MN_FX.gen;
  g.classList.add('shake');
  Object.keys(MN.flags).forEach(function(k){
    var p=k.split(','), fx=+p[0], fy=+p[1];
    var hit=mines.some(function(m){ return m.x===fx&&m.y===fy; });
    if(hit) return;
    var el=mnCellEl(fx,fy); if(!el) return;
    el.classList.remove('flag','fx-flag'); el.classList.add('wrong');
    var nEl=el.querySelector('.mn-n'); if(nEl) nEl.textContent='✕';
  });
  function show(m){
    if(gen!==MN_FX.gen) return;
    var el=mnCellEl(m.x,m.y); if(!el) return;
    el.classList.add('boom');
    var nEl=el.querySelector('.mn-n'); if(nEl) nEl.textContent='✱';
    if(!mnReduce()) el.classList.add('fx-boom');
  }
  if(mnReduce()){ mines.forEach(show); return; }
  var rings={};
  mines.forEach(function(m){
    var r=Math.round(Math.hypot(m.x-ox,m.y-oy));
    (rings[r]=rings[r]||[]).push(m);
  });
  Object.keys(rings).map(Number).sort(function(a,b){return a-b;}).forEach(function(d,i){
    mnFxAt(function(){ rings[d].forEach(show); }, i*55);
  });
}
// 弱网重试壳：只有「连不上」这类网络失败重试一次，业务错误（已过期 / 坐标不对）原样上抛。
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
    // 插旗分支：纯本地操作，一次请求都不发（服务端只认翻格）；旗只影响显示与剩余雷数。
    if(el.classList.contains('open')) return;
    el.classList.toggle('flag');
    if(el.classList.contains('flag')){
      MN.flags[x+','+y]=1;
      // 弹入只在玩家主动插旗时播；mnPaintLive 恢复的旗不带这个类，不会重播一片
      if(!mnReduce()) el.classList.add('fx-flag');
    }else{
      delete MN.flags[x+','+y];
      el.classList.remove('fx-flag');
    }
    $('mnLeft').textContent=MN.n-Object.keys(MN.flags).length;
    mnSave();
    return;
  }
  if(el.classList.contains('flag')||el.classList.contains('open')) return;
  mnFxFlush();          // 上一波没播完又点：先快进补完，避免两波叠着改同一批节点
  if(!MN.t0){ MN.t0=Date.now(); var c0=$('mnClock'); if(c0) c0.textContent='0.0s'; }
  if(!MN.timer) MN.timer=setInterval(function(){
    var el2=$('mnClock'); if(el2) el2.textContent=((Date.now()-MN.t0)/1000).toFixed(1)+'s';
  },200);
  mnClickReq(x,y,0,function(err,d){
    if(err){
      if(MN.tok===null) return;
      if(/已经过期/.test(err)){
        if(MN.done) return;   // 终局后手快的第二发：结算画面留着,别自动开新局冲掉
        mnClear(); minesMsg('上一局已过期，开新一局',true); setTimeout(function(){ minesNew(MN.diff); },600); return;
      }
      minesMsg(err,true); return;
    }
    if(d.mine){
      MN.done=true; mnClear(); clearInterval(MN.timer);
      mnViewBarSync();                   // 终局棋盘带 ✱/结算卡，别让人切换模式把它重建没了
      mnFxClear();                       // 终局：作废在途翻格波，再起爆炸波
      var hit=mnCell(x,y,'boom','✱'); if(hit) hit.classList.add('blast');
      mnBoomWave(d.mines||[],x,y);      // 落点红环 + 其余雷按距离亮 + 误旗打叉
      minesMsg(d.hardship
        ? '踩雷了 · 今日收益已降速'+(d.gain?' +'+d.gain+' 分':'，本局不加分')
        : '踩雷了 · 辛苦费 +'+d.gain+' 分',true);
      var s=$('minesStage');
      var box=document.createElement('div');
      box.className='solo-result mn-result';
      box.innerHTML='<button class="btn primary" id="mnAgain">再来一局</button>';
      s.appendChild(box);
      box.scrollIntoView({behavior:'smooth',block:'nearest'});  /* I-01c：结算别藏在棋盘下面等人滑 */
      $('mnAgain').onclick=function(){ minesNew(MN.diff); };
      return;
    }
    /* 权威数据先全量落盘（掉线恢复 / 竖排翻转重建都靠它），视觉再按波前释放 */
    var cells=d.cells||[];
    cells.forEach(function(c){
      MN.opened.push(c);
      delete MN.flags[c.x+','+c.y];   // 旗纯本地显示：格子被服务端翻开就自动撤旗，剩余雷数才对
    });
    var lf=$('mnLeft'); if(lf) lf.textContent=MN.n-Object.keys(MN.flags).length;
    mnSave();
    var revealMs=mnRevealWave(cells,x,y);
    if(d.over&&d.win){
      // 通关判定在服务端（翻开数 == 总格数 − 雷数）；pts 只在通关时下发，踩雷没有总积分可刷。
      MN.done=true; mnClear(); clearInterval(MN.timer);
      mnViewBarSync();                   // 同上：通关结算期间隐藏切换栏
      minesMsg('通关！'+d.secs+'s · +'+d.gain+' 分'+((d.best==null||d.secs<d.best)?'（新纪录）':''));
      var s2=$('minesStage');
      var box2=document.createElement('div');
      box2.className='solo-result mn-result';
      box2.innerHTML='<div class="tag">'+DIFF_CN[MN.diff]+' CLEAR</div><div style="margin:10px 0">'+d.secs+'s · '+esc(d.tier||'')+'</div>'
        +'<div class="mn-best">本次 <b>'+d.secs+'s</b> · 历史最快 '+(d.best==null?'—':d.best+'s')+'</div>'
        +'<div class="hint">+'+d.gain+' 分（今天头 150 分全额，往后越玩越少'
        +(d.hardship?'；今日收益已降速':'')+')</div>'
        +'<div style="margin-top:14px"><button class="btn primary" id="mnAgain">再来一局</button></div>';
      s2.appendChild(box2);
      $('mnAgain').onclick=function(){ minesNew(MN.diff); };
      /* 消散波 → 金线波 → 才滚到结算卡：别在波播到一半把棋盘推出视口 */
      mnFxAt(function(){
        mnWave(x,y);
        mnFxAt(function(){ box2.scrollIntoView({behavior:'smooth',block:'center'}); }, 420);
      }, revealMs);
      if(d.pts!=null) ptsSet(d.pts);
      minesLb();
    }
  });
}
/* 通关光波：以最后一击为原点，按圆形距离逐环点亮已开格那条 1px 淡格线。
   只加 waved，动画本体在 index.html 的 mnLine（no-preference 下才定义）。
   JS 逐环触发 = 同一时刻只有一圈在动，不再给 480 格全挂 --wd 动画。 */
function mnWave(ox,oy){
  var g=$('mnGrid'); if(!g||mnReduce()) return;
  var gen=MN_FX.gen, rings={};
  for(var y=0;y<MN.rows;y++) for(var x=0;x<MN.cols;x++){
    var r=Math.round(Math.hypot(x-ox,y-oy));
    (rings[r]=rings[r]||[]).push(mnCellEl(x,y));
  }
  Object.keys(rings).map(Number).sort(function(a,b){return a-b;}).forEach(function(d,i){
    mnFxAt(function(){
      if(gen!==MN_FX.gen) return;
      rings[d].forEach(function(el){ if(el) el.classList.add('waved'); });
    }, i*58);
  });
}
// 取格子统一走这里，别再手写下标公式：横排下标 = y*cols+x（「先 y 后 x」生成），
// 竖排视觉转置下标 = x*rows+y（「先 x 后 y」生成，视觉行=逻辑 x、视觉列=逻辑 y）。
// 棋盘被换掉时可能取到 null，调用方要容忍。
function mnCellEl(x,y){
  var g=$('mnGrid'); if(!g) return null;
  return g.children[MN.tr ? x*MN.rows+y : y*MN.cols+x];
}
function mnCell(x,y,cls,text){
  var el=mnCellEl(x,y);
  if(!el) return el;
  el.classList.add(cls);
  if(!el.classList.contains('open')) el.classList.add('open');
  if(cls==='flag') el.classList.add('flag');
  if(text!==undefined){ var nEl=el.querySelector('.mn-n'); if(nEl) nEl.textContent=text; }
  return el;
}

export { MN, renderMines };
