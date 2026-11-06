/* http.js — 统一请求层（前端拆分第 2 步，2026-11-06）
 * 职责：① KINV 口令的存取与自愈（原 boot.js L17-29 逐字迁入）
 *       ② gjson：gate-aware JSON 解析（401 + 本地有口令 → 自动重新进站）
 *       ③ apiPost：统一 POST 形状（JSON 头 + 序列化），调用方保留各自错误处理
 * 不做：GET 的 404→gone 语义（roomPollSafe 等属业务层，留在各模块） */

// invite code travels with the link (?k=); remembered so copied invites carry it
var KINV='';
export function setKinv(k){ KINV=k||''; }
export function getKinv(){ return KINV; }

export function gjson(r){
  // gate-aware json: 进站 cookie 丢了（换浏览器/清 cookie）时，用记住的口令自动重新进站
  if(r.status===401 && KINV){
    location.replace(location.pathname+'?k='+encodeURIComponent(KINV));
    throw new Error('gate');
  }
  return r.json();
}

// 自愈：localStorage 里没有口令时，向服务端要一份（有 gate cookie = 已有权知道）
export function healGateCode(){
  if(!KINV){ fetch('/api/gate/code').then(function(r){ return r.ok?r.json():null; })
    .then(function(d){ if(d&&d.code){ setKinv(d.code); try{ localStorage.setItem('gq-k',KINV); }catch(e){} } })
    .catch(function(){}); }
}

// 统一 POST：所有 /api/* 写操作的公共形状（method/headers/序列化），返回原始 fetch promise
export function apiPost(url, body){
  return fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body===undefined?{}:body)});
}
