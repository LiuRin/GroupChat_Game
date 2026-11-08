/* core.js — 基础工具层：DOM 查找 / 转义 / 模板 / toast（前端拆分第 1 步，2026-11-06）
 * 原则：只放零依赖的叶子函数；showView 因写 view 状态 + 依赖各游戏渲染，留 boot.js。
 * tpl/raw 是新增能力：插值默认转义，显式 raw 逃生口（逐步替换 104 处裸 innerHTML 拼接） */

export function $(id){ return document.getElementById(id); }

/* 公共 HTML 转义口：`& < > " '` 五个实体，null/undefined 归空串。
 * 约定：任何来自服务端或用户输入的文本，进 innerHTML / 属性值之前必须先过 esc。
 * 它只负责 HTML 上下文，不要拿它拼 JS 字面量或 URL。 */
export function esc(s){ return String(s==null?'':s).replace(/[&<>"']/g,function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }

/* 左补零：`w` 是目标显示宽度（计时器 00:07、验证码位数、房号）。
 * 只补不截：超过 `w` 位原样返回，要截断由调用方自己 slice。 */
export function pad(n,w){ return String(n).padStart(w,'0'); }

/* 模板插值默认转义：tpl`<b>${x}</b>` —— 忘不了；确需 HTML 原文用 raw(x) */
export const raw = s => s;
/* 插值一律先 String 再 esc：数组会变成逗号串、对象变 [object Object]；
 * 模板字面量本身不过滤，别把用户输入写进模板本体的源码里。
 * 插值少于占位时补空串（不抛错）。 */
export const tpl = (s, ...v) => s.reduce((a, str, i) =>
  a + str + (i < v.length ? esc(v[i]) : ''), '');

/* ---------- toast：加分了就得让人看见 ---------- */
/* `html` 原样写入，不做转义：动态内容由调用方 esc，这里只收静态标签片段。
 * 容器懒创建（首次调用时挂到 body），多条纵向堆叠；3 秒后自动移除，无回调。 */
export function toast(html){
  var wrap=document.getElementById('toastWrap');
  if(!wrap){ wrap=document.createElement('div'); wrap.id='toastWrap'; wrap.className='toast-wrap'; document.body.appendChild(wrap); }
  var t=document.createElement('div'); t.className='toast'; t.innerHTML=html;
  wrap.appendChild(t);
  setTimeout(function(){ t.remove(); },3000);  // 和 CSS 的消失动画同步
}
/* 加分提示：`n` 必须是数字（直接拼进 `<b>`，不做转义）；`label` 会先 esc。
 * `n` 为 0 / null 时静默返回——避免弹「+0 分」。 */
export function toastPts(n,label){
  if(!n) return;
  toast((label?esc(label)+' ':'')+'<b>+'+n+' 分</b>');
}

/* R2（2026-11-08）：越过当日阈值后收益 ×0.3 向下取整，不再是「辛苦分 1 分」。
   与服务端 hardship 标记配套；文案别再写保底 1 分。 */
export const HARDSHIP_TIP = '今日收益已降速，本局按 30% 发放';
export function toastGrant(n,label,hard){
  if(hard){
    toast((label?esc(label)+' ':'')+(n>0?('<b>+'+n+' 分</b> · '):'')+'今日收益已降速');
    return;
  }
  toastPts(n,label);
}

/* A-03:整壳重建后把焦点还给原输入框(手机软键盘不收)。container 内的
   activeElement 带 id 时记录 id+光标位,重建完成后恢复 */
/* 契约：`rebuild` 必须同步重建完、新节点已挂回文档；只认带 id 的元素
 * （无 id 的焦点位置无从找回）。元素被移除或类型变了就静默放弃，不抛错。 */
export function restoreFocusAfter(container, rebuild){
  var ae=document.activeElement;
  var fid=ae&&container&&container.contains(ae)?ae.id:null;
  var sel=(ae&&typeof ae.selectionStart==='number')?[ae.selectionStart,ae.selectionEnd]:null;
  rebuild();
  if(fid){
    var el=document.getElementById(fid);
    if(el){ el.focus(); if(sel&&typeof el.setSelectionRange==='function'){ try{ el.setSelectionRange(sel[0],sel[1]); }catch(e){} } }
  }
}

/* 拍板口 17:越屏提醒——后台标签页/切走的玩家靠标题闪烁+短合成音拉回来。
   AudioContext 必须等一次用户手势才能出声(浏览器政策):第一次点击页面时
   静默建好,没解锁就只闪标题不吵人 */
var _NOTIF={timer:null,base:null,ac:null,armed:false};
function _notifArm(){ if(_NOTIF.armed) return; _NOTIF.armed=true;
  try{ _NOTIF.ac=new (window.AudioContext||window.webkitAudioContext)(); }catch(e){} }
document.addEventListener('click',_notifArm);
document.addEventListener('keydown',_notifArm);
/* `label` 拼进 document.title（纯文本，不进 HTML，不用 esc，但别塞换行）。
 * `withSound` 只在首个用户手势解锁过 AudioContext 后才响，否则纯闪标题。
 * 连续调用会重置 6 秒计时；回前台（visibilitychange）立即恢复原标题。 */
export function notify(label,withSound){
  if(!_NOTIF.base) _NOTIF.base=document.title;
  document.title='🔔 '+label;
  if(withSound&&_NOTIF.ac){ try{
    var t=_NOTIF.ac.currentTime;
    [[880,0],[660,0.15]].forEach(function(p){
      var o=_NOTIF.ac.createOscillator(), g=_NOTIF.ac.createGain();
      o.frequency.value=p[0];
      g.gain.setValueAtTime(0.15,t+p[1]);
      g.gain.exponentialRampToValueAtTime(0.01,t+p[1]+0.12);
      o.connect(g); g.connect(_NOTIF.ac.destination);
      o.start(t+p[1]); o.stop(t+p[1]+0.13);
    });
  }catch(e){} }
  clearTimeout(_NOTIF.timer);
  _NOTIF.timer=setTimeout(function(){ document.title=_NOTIF.base; },6000);
}
document.addEventListener('visibilitychange',function(){
  if(!_NOTIF.base) return;
  if(!document.hidden) document.title=_NOTIF.base;   // 回前台恢复标题
});
