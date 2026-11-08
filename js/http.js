/* http.js — 统一请求层（前端拆分第 2 步，2026-11-06）
 * 职责：① KINV 口令的存取与自愈（原 boot.js L17-29 逐字迁入）
 *       ② gjson：gate-aware JSON 解析（401 + 本地有口令 → 自动重新进站）
 *       ③ apiPost：统一 POST 形状（JSON 头 + 序列化），调用方保留各自错误处理
 * 不做：GET 的 404→gone 语义（roomPollSafe 等属业务层，留在各模块） */

// invite code travels with the link (?k=); remembered so copied invites carry it
/* 口令只活在内存里的这份模块单例：刷新后由 boot.js 从 localStorage 的 `gq-k`
 * 还原（或从 ?k= 取），这里不直接读写存储，避免和 boot 的解析互相覆盖。
 * 为空 = 复制邀请时不会带 k 参数。 */
var KINV='';
export function setKinv(k){ KINV=k||''; }
export function getKinv(){ return KINV; }

/* 返回已解析的 JSON（promise）；非 401 一律走 r.json()，HTTP 状态码交给调用方判断
 * （r.ok=false 的业务错误照样能解出 {error}）。
 * 401 且内存里有口令时整页重进，本函数不会正常返回——throw 'gate' 只是让调用方的
 * `.catch` 别把它当网络错误弹提示。 */
export function gjson(r){
  // gate-aware json: 进站 cookie 丢了（换浏览器/清 cookie）时，用记住的口令自动重新进站
  if(r.status===401 && KINV){
    location.replace(location.pathname+'?k='+encodeURIComponent(KINV));
    throw new Error('gate');
  }
  return r.json();
}

// 自愈：localStorage 里没有口令时，向服务端要一份（有 gate cookie = 已有权知道）
/* 只在内存口令为空时补一次：GET /api/gate/code 回 {code}，要求请求已过门禁（cookie）。
 * 异步、无回调、失败静默（下次刷新还会再试）；成功后同时写内存和 localStorage。 */
export function healGateCode(){
  if(!KINV){ fetch('/api/gate/code').then(function(r){ return r.ok?r.json():null; })
    .then(function(d){ if(d&&d.code){ setKinv(d.code); try{ localStorage.setItem('gq-k',KINV); }catch(e){} } })
    .catch(function(){}); }
}

// 统一 POST：所有 /api/* 写操作的公共形状（method/headers/序列化），返回原始 fetch promise
/* `body` 省略时发 `{}`；不显式设 credentials（同源默认带 gate cookie，别改）。
 * R1（2026-11-08）：匿名写入口会回 403 needRegister——这里把请求挂起、弹注册框，
 * 注册/登录完成后用新通行证重发**同一个请求**，调用方的 .then 照常拿到结果，
 * 玩家视角就是「原地回到刚才想干的事」，不用回首页重进。 */
function _post(url, body, mayRetry){
  return fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body===undefined?{}:body)})
    .then(function(r){
      if(!mayRetry || r.status!==403 || url.indexOf('/api/auth/')===0
         || typeof window.GQ_REG_GATE!=='function') return r;
      return r.clone().json().catch(function(){ return null; }).then(function(d){
        if(!d || !d.needRegister) return r;
        return window.GQ_REG_GATE(d.error||'注册后才能开始').then(function(){
          var b=body===undefined?{}:body;
          if(b && typeof window.GQ_PASSINFO==='function'){
            var pi=window.GQ_PASSINFO();
            if(pi && pi.id) b=Object.assign({},b,{pass:pi.id,sig:pi.sig});
          }
          return _post(url,b,false);
        });
      });
    });
}
export function apiPost(url, body){ return _post(url, body, true); }
