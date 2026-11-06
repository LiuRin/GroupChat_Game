/* core.js — 基础工具层：DOM 查找 / 转义 / 模板 / toast（前端拆分第 1 步，2026-11-06）
 * 原则：只放零依赖的叶子函数；showView 因写 view 状态 + 依赖各游戏渲染，留 boot.js。
 * tpl/raw 是新增能力：插值默认转义，显式 raw 逃生口（逐步替换 104 处裸 innerHTML 拼接） */

export function $(id){ return document.getElementById(id); }

export function esc(s){ return String(s==null?'':s).replace(/[&<>"']/g,function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }

export function pad(n,w){ return String(n).padStart(w,'0'); }

/* 模板插值默认转义：tpl`<b>${x}</b>` —— 忘不了；确需 HTML 原文用 raw(x) */
export const raw = s => s;
export const tpl = (s, ...v) => s.reduce((a, str, i) =>
  a + str + (i < v.length ? esc(v[i]) : ''), '');

/* ---------- toast：加分了就得让人看见 ---------- */
export function toast(html){
  var wrap=document.getElementById('toastWrap');
  if(!wrap){ wrap=document.createElement('div'); wrap.id='toastWrap'; wrap.className='toast-wrap'; document.body.appendChild(wrap); }
  var t=document.createElement('div'); t.className='toast'; t.innerHTML=html;
  wrap.appendChild(t);
  setTimeout(function(){ t.remove(); },3000);  // 和 CSS 的消失动画同步
}
export function toastPts(n,label){
  if(!n) return;
  toast((label?esc(label)+' ':'')+'<b>+'+n+' 分</b>');
}
