/* solo.js — 单人游戏共用助手（前端拆分步 5：扫雷拆出时落位）
 * 依赖：store.js（S）、room.js（roomPost） */
import { S } from './store.js';
import { roomPost } from './room.js';

function soloPost(url,body,cb){
  var p=body||{}; p.pass=S.PASS&&S.PASS.id; p.sig=S.PASS&&S.PASS.sig;
  roomPost(url,p,cb);
}
export { soloPost };
