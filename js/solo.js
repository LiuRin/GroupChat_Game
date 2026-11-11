/* solo.js — 单人游戏共用助手（前端拆分步 5：扫雷拆出时落位）
 * 依赖：store.js（S）、room.js（roomPost） */
/* 本助手只管「POST 形状 + 凭证注入」，不假设具体动作：
 * 记忆三件套走 /api/{chimp,num,seq}/{start,clear,end}（见 gq/games/memory.py 头注），
 * 扫雷走 /api/mines/{new,click}（见 gq/games/mines.py 头注）。
 * token 由各开局接口下发，后续请求原样回传；记忆类的 end 是一次性的，重复会 400。 */
import { S } from './store.js';
import { roomPost, loadLeaderboard } from './room.js';
import { $, esc } from './core.js';

/* 单人游戏请求的统一入口：自动注入 pass/sig（服务端验签），body 缺省按 {} 发。
 * 注意：会就地把 pass/sig 写进传入的 body 对象——同一个对象别复用到别处。 */
function soloPost(url,body,cb){
  /* S.PASS 未就绪时 pass/sig 为 null，服务端按匿名请求处理 */
  var p=body||{}; p.pass=S.PASS&&S.PASS.id; p.sig=S.PASS&&S.PASS.sig;
  /* 错误语义全交给 roomPost：网络/解析失败也转成回调的 err 字符串 */
  roomPost(url,p,cb);
}
/* 回调形状沿用 room.js 的 roomPost：(err, d)，err 为中文串（网络失败也算 err），
 * d 是解析后的响应体。单人玩法不建房、没有座位会话：token 由各开局接口下发，
 * 后续 clear / end / click 原样回传即可。 */
// 三条命画成 ●●○；3 是服务端 mem.py 的初始命（两边写死一致，改上限要一起改）
function livesStr(n){ var s=''; for(var i=0;i<3;i++) s+=(i<n?'●':'<i>○</i>'); return s; }
function soloLb(board,elId,unit){
  loadLeaderboard(board,elId,function(x){
    return '<div class="d-item"><b>'+esc(x.name)+'</b>'+x.level+' '+unit+' · '+esc(x.tier)+'</div>';
  });
}
function soloOver(stageId,game,label,unit,over,gain,restart){
  var s=$(stageId);
  s.innerHTML='<div class="solo-result"><div class="tag">GAME OVER</div>'
    +'<div style="margin:12px 0">最高 <b>'+over.level+'</b> '+unit+' · '+esc(over.tier||'')+'</div>'
    +'<div class="hint">'+(gain?('+'+gain+' 分已入账（今天头 150 分全额，往后越玩越少）'):'这局没拿到分，再来一把')+'</div>'
    +'<div style="margin-top:16px"><button class="btn primary" id="'+game+'Go">再来一局</button></div></div>';
  $(game+'Go').onclick=restart;
}

export { soloPost, livesStr, soloLb, soloOver };
