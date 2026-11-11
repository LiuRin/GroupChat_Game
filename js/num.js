/* num.js — 验证码记忆：展示、作答与局次定时器 */
import { S } from './store.js';
import { $, esc } from './core.js';
import { roomStatus } from './room.js';
import { soloPost, livesStr, soloLb, soloOver } from './solo.js';

/* ---- num ---- */
// NM = 验证码记忆的当前局：tok/level/lives 同上；gen 是「这一局」的代号（每开新局 +1），
// 交卷后要等 900–1400ms 才换下一串，那个延时回调必须拿 gen 比对，否则上一局的定时器会顶掉新一局；
// timer=展示或过场的延时句柄，离开与重开时清理
var NM={tok:null,level:0,lives:3,gen:0,timer:null};
function numStop(){
  clearTimeout(NM.timer); NM.timer=null;
  NM.gen++;
}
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
  $('numStage').innerHTML='<div class="solo-result"><button class="btn primary big" id="numGo0">开始 · 从 4 位起 →</button>'
    +'<div class="composer-status" id="numStatus"></div></div>';   // 开局失败（断网/服务端拒绝）也要有地方显示
  $('numGo0').onclick=numStart;
}
function numStart(){
  numStop();
  var gen=NM.gen;
  soloPost('/api/num/start',{},function(err,d){
    if(gen!==NM.gen) return;
    if(err){
      if(/过期|重新开始/.test(err)){ numIdle(); numMsg('这一局过期了，点「开始」来一局新的',true); return; }
      numMsg(err,true); return;
    }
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
  var gen=NM.gen;
  NM.timer=setTimeout(function(){
    if(S.view!=='num'||gen!==NM.gen) return;
    NM.timer=null;
    $('numDigits').textContent='藏好了，凭记忆输回来';
    var inp=$('numIn'); inp.hidden=false; $('numGo').hidden=false; inp.focus();
  },ms);
  $('numGo').onclick=numSubmit;
  $('numIn').onkeydown=function(e){ if(e.key==='Enter') numSubmit(); };
}
function numSubmit(){
  var btn=$('numGo'); if(btn&&btn.disabled) return;   // 按钮和回车共用同一道关口，防同 token 连发两次
  var gen=NM.gen;   // 交卷时快照：setTimeout 回调里要跟它比，别引用 numStart 的局部变量
  var v=$('numIn').value.trim();
  if(!/^\d+$/.test(v)){ numMsg('只填数字',true); return; }
  $('numGo').disabled=true;
  soloPost('/api/num/clear',{token:NM.tok,answer:v},function(err,d){
    if(gen!==NM.gen) return;
    $('numGo').disabled=false;
    if(err){ numMsg(err,true); return; }
    var wait=900;
    if(d.ok){
      NM.level=d.level; NM.lives=d.lives;
      numMsg('对！加到 '+d.level+' 位');
      numFlash('✓ 对！升到 '+d.level+' 位','var(--mint)',wait);
    }
    else if(d.over){ soloOver('numStage','num','验证码记忆','位',d,d.gain,numStart); return; }
    else {
      NM.level=d.level; NM.lives=d.lives;
      numMsg('错了，同位数换一串再来 · 剩 '+d.lives+' 命',true);
      numFlash('✗ 错了 · 正确答案 '+esc(d.truth||'?'),'var(--red)',1400);
      wait=1400;
    }
    NM.timer=setTimeout(function(){ if(S.view==='num'&&gen===NM.gen) numShow(d.view.digits); },wait);
  });
}
function numFlash(msg,color,ms){
  $('numStage').innerHTML='<div class="solo-result"><div class="solo-big" style="color:'+color+'">'+msg+'</div>'
    +'<div class="hint">马上来下一串…</div>'
    +'<div class="composer-status" id="numStatus"></div></div>';   // 整块替换后要留回状态位，否则这段窗口里的报错无处可写
}

export { NM, renderNum, numStop };
