/* mines.js — 扫雷前端（前端拆分步 5 第三个游戏）
 * 从 boot.js 逐字迁出（2026-11-06）：会话/恢复/三难度/棋盘渲染/点击/长插旗/榜单。
 * 依赖：core.js（$/esc）、store.js（S）、room.js（roomStatus/loadLeaderboard/ptsSet）、solo.js（soloPost） */
/* 本文件最容易踩的坑：
   ① 单人局没有房间轮询：服务端只在每次 POST 的响应里回权威状态，前端不主动拉。
   ② 雷图 / 已开格 / 计时都在服务端 SESSIONS[token]（TTL 30 分钟）；本地存的只是显示快照，
      两边对不上时一律以服务端回包为准。插旗纯前端，服务端不认。 */
import { $, esc } from './core.js';
import { S } from './store.js';
import { roomStatus, loadLeaderboard, ptsSet } from './room.js';
import { soloPost } from './solo.js';

/* ---- mines ---- */
// tok 是服务端那一局的句柄（唯一的权威凭据）；flags/left 是纯显示用的本地状态（服务端不认旗）；
// t0 是首击的本地时刻，只喂左上角表针，真成绩由服务端从首击算；done 是终局闩，挡住终局后的补点。
var MN={tok:null,cols:9,rows:9,n:10,diff:'beg',flag:false,flags:{},left:0,t0:0,timer:null,done:true,opened:[],tr:false};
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
/* 格宽 = 可用宽 / 列数，夹在 [下限, 上限] 之间：
   下限保住小屏可点性（不比原来小），上限避免大屏把 9×9 撑成巨块。
   竖排（视觉转置，只有宽>高的高级 30×16 会走到）：视觉列数换成逻辑行数，
   下限放宽到 20（拍板 A：竖排按横排的 28 下限，16 列在窄屏也放不下；20px 长按仍可用，插旗模式兜底） */
function mnRawPx(cols){
  var st=$('minesStage');
  var avail=st?st.clientWidth:0;
  if(!avail) avail=Math.max(240,Math.min(innerWidth-40,1150));
  return Math.floor((avail-(cols-1)*2)/cols);
}
function mnLo(diff,vertical){
  if(vertical) return 20;
  return diff==='beg'?32:(diff==='inter'?30:28);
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
  return mnRawPx(MN.cols)<mnLo(MN.diff,false);
}
function mnCellPx(vertical){
  var cols=vertical?MN.rows:MN.cols;
  return Math.max(mnLo(MN.diff,vertical),Math.min(mnHi(MN.diff),mnRawPx(cols)));
}
function mnFit(){
  var g=$('mnGrid'); if(!g) return;
  var px=mnCellPx(MN.tr)+'px';
  var cols=MN.tr?MN.rows:MN.cols;
  g.style.setProperty('--mncell',px);
  g.style.gridTemplateColumns='repeat('+cols+','+px+')';
  g.style.setProperty('--mnfs',Math.max(14,Math.min(20,Math.round(px*0.42)))+'px');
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
  }
});
// 进本视图的唯一入口（boot.js showView 调）：先恢复旧局，没有可恢复的才开新局（A-38：
// 原来无条件 new，快照必被覆盖）；三个难度的榜单各自拉一次。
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
// 每次整块重建棋盘：监听挂在新节点上，随旧节点一起丢弃，不需要手动解绑。
function mnBuildStage(){
  // 进场先定方向（读的是 minesStage 此刻的宽度）：竖排 = 视觉转置，视觉列数取逻辑行数
  MN.tr=mnUseVertical();
  var cellPx=mnCellPx(MN.tr)+'px';
  var dispCols=MN.tr?MN.rows:MN.cols;
  var g='<div class="solo-head"><span class="tag">'+DIFF_CN[MN.diff]+' · 剩 <span id="mnLeft">'+MN.left+'</span> 雷 · <span id="mnClock">0.0s</span></span>'
    +'<button class="btn small" id="mnFlag">'+(MN.flag?'插旗中（点击还原）':'插旗模式')+'</button></div>'
    +'<div class="mn-grid" id="mnGrid" style="--mncell:'+cellPx+';grid-template-columns:repeat('+dispCols+','+cellPx+')">';
  // 生成顺序必须跟 mnCellEl 的下标公式配对：横排先 y 后 x（下标 y*cols+x），
  // 竖排（视觉行=逻辑 x）先 x 后 y（下标 x*rows+y）
  if(MN.tr){
    for(var x=0;x<MN.cols;x++) for(var y=0;y<MN.rows;y++)
      g+='<button class="mn-cell" data-x="'+x+'" data-y="'+y+'"></button>';
  }else{
    for(var y=0;y<MN.rows;y++) for(var x=0;x<MN.cols;x++)
      g+='<button class="mn-cell" data-x="'+x+'" data-y="'+y+'"></button>';
  }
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
      if(/已经过期/.test(err)){
        if(MN.done) return;   // 终局后手快的第二发：结算画面留着,别自动开新局冲掉
        mnClear(); minesMsg('上一局已过期，开新一局',true); setTimeout(function(){ minesNew(MN.diff); },600); return;
      }
      minesMsg(err,true); return;
    }
    if(d.mine){
      MN.done=true; mnClear(); clearInterval(MN.timer);
      d.mines.forEach(function(m){ mnCell(m.x,m.y,'boom','✱'); });
      mnCell(x,y,'boom','✱');
      minesMsg(d.hardship
        ? '踩雷了 · 今日收益已降速'+(d.gain?' +'+d.gain+' 分':'，本局不加分')
        : '踩雷了 · 辛苦费 +'+d.gain+' 分',true);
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
      // 通关判定在服务端（翻开数 == 总格数 − 雷数）；pts 只在通关时下发，踩雷没有总积分可刷。
      MN.done=true; mnClear(); clearInterval(MN.timer);
      mnWave(x,y);   /* I-17：棋盘本身要有反馈——赢了不能只靠下面那行小字 */
      minesMsg('通关！'+d.secs+'s · +'+d.gain+' 分'+((d.best==null||d.secs<d.best)?'（新纪录）':''));
      var s2=$('minesStage');
      var box2=document.createElement('div');
      box2.className='solo-result';
      box2.innerHTML='<div class="tag">'+DIFF_CN[MN.diff]+' CLEAR</div><div style="margin:10px 0">'+d.secs+'s · '+esc(d.tier||'')+'</div>'
        +'<div class="hint">+'+d.gain+' 分（今天头 150 分全额，往后越玩越少'
        +(d.hardship?'；今日收益已降速':'')+')</div>'
        +'<div style="margin-top:14px"><button class="btn primary" id="mnAgain">再来一局</button></div>';
      s2.appendChild(box2);
      box2.scrollIntoView({behavior:'smooth',block:'center'});  /* I-01c 通关要看得见；I-17 配光波改 center，让棋盘和结算同屏 */
      $('mnAgain').onclick=function(){ minesNew(MN.diff); };
      if(d.pts!=null) ptsSet(d.pts);
      minesLb();
    }
  });
}
/* I-17 通关光波：以最后一击为原点，按曼哈顿距离给每格排延迟，一波从落点向外扫亮。
   只写 --wd + 挂一个类，动画本体在 index.html（reduced-motion 下整段不定义 = 不播）。
   高级 30×16 对角 44 格，步长压到 14ms 免得波要跑一秒多才收尾。 */
function mnWave(ox,oy){
  var g=$('mnGrid'); if(!g) return;
  var step=(MN.cols*MN.rows>200)?14:26;
  for(var y=0;y<MN.rows;y++) for(var x=0;x<MN.cols;x++){
    var el=mnCellEl(x,y);
    if(!el) continue;
    el.style.setProperty('--wd',((Math.abs(x-ox)+Math.abs(y-oy))*step)+'ms');
    el.classList.add('waved');
  }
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
  if(text!==undefined) el.textContent=text;
  return el;
}

export { MN, renderMines };
