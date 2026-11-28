/* rogue.js — 肉鸽牌局（扑克牌型 roguelike，Balatro 式垂直切片）
 * 规格来源：docs/ROGUE-SCHEMA.md（原 ROGUE-PLAN §0/§5；冻结口径：抽 8、每关 4 手出牌 + 3 次弃牌、每手 1–5 张）
 * 架构：服务端逐手权威结算，前端纯渲染 + 动画编排；回包先全量落内存，显示按 B.4 队列释放。
 * 断线恢复：localStorage `gq-rogue-live` 只存 token（B.1）；进视图 GET 一次性拉取，切走视图零请求
 *   （B.7.1：不做 soloAbandon，靠服务端 TTL 3h 接回；局内零轮询，每次 POST 回包即最新）。
 * 联调开关：下面 LIVE 一行——P2 服务端就绪后改 true 即切真接口，其余零改动。 */
import { $, esc, toast, toastGrant } from './core.js';
import { S } from './store.js';
import { roomStatus } from './room.js';
import { confirmAction } from './ui.js';
import { gjson, apiPost } from './http.js';
import { rgPreview, rgPreviewBase, rgLevelNum, rgTypeOrder, rgBossBlocked, rgHandVoid, rgBossEff, rgShopChrome } from './rogue_preview.js';

/* ★★★ P2 联调开关：改成 true 即走真接口 /api/rogue/*（形状见 ROGUE-SCHEMA.md）；联调只改这一行 ★★★ */
const LIVE = true;

/* ---------- 会话内存（权威回包快照；localStorage 只存 token） ---------- */
var RG = { token:null, st:null, shop:null, sel:[], pending:false, anim:false,
           sort:'rank', bubble:null, upgOpen:true, played:null, hold:null,
           modal:null, typeOpen:null, dexData:null, dexLoading:false, lastDealKey:null,
           playBase:null, burst:false, cashing:false, jokerChips:0, refMap:null,
           tagReveal:null,
           /* P7-3 消耗品：consUid=详情弹层选中的槽 uid；useMode=目标类塔罗
              选牌模式 {uid,max,name}；pack=补充包待选内容（买后/恢复时；
              PC：packChoose=最多可选张数 Normal/Jumbo 1、Mega 2，
              packSel=多选模式的已选下标集合，packName=包名展示） */
           consUid:null, useMode:null, pack:null, packChoose:1, packSel:[], packName:'',
           /* P11 图鉴分档筛选（纯前端视图态，不影响服务端回包） */
           dexFilter:'all', dexTab:'jokers',
           /* 牌组选择（2026-11-15）：decks=服务端列表缓存；deckSel 存本地，
              只在开局时提交，局中不可换。 */
           decks:null, decksLoading:false, deckSel:'normal',
           /* 赌注难度（S1，2026-11-17）：stakes=服务端列表缓存；stakeSel 存本地，
              只在开局时提交，局中不可换（Balatro 同款：累积式，选高档=前档全生效）。 */
           stakes:null, stakesLoading:false, stakeSel:'white',
           /* 挑战牌组（C1，2026-11-17）：challenges=服务端列表缓存；challengeSel
              存本地（''=普通开局），只在开局时提交。挑战自带牌组/赌注时开局页
              锁定对应入口（服务端权威覆盖，前端只提示）。 */
           challenges:null, challengesLoading:false, challengeSel:'',
           /* 危机合约（CC，2026-11-17）：cc=服务端列表缓存（{debuffs,buffs}）；
              ccSel=已确认选择 {debuffs:[],buffs:[],specialty}（存本地，开局时
              整包提交）；ccTmp=弹层内的工作副本（确认才落 ccSel，关闭即弃）。
              挑战选中时 CC 入口锁定；服务端 cc_check 权威校验，前端只做预检。 */
           cc:null, ccLoading:false, ccSel:{debuffs:[],buffs:[],specialty:''}, ccTmp:null,
           /* 道具（ITEM，2026-11-18）：items=服务端列表缓存；owned=库存
              {id:count}；itemsPts=当前积分（商城按钮预判用，服务端权威）；
              itemSel=已选择携带的道具（存本地，开局时提交、服务端扣库存）；
              itemBusy=请求中的购买 id（购买按钮 loading/禁用，防连点重复扣分）。
              挑战选中时道具入口锁定（挑战局禁带道具，服务端也拦）。 */
           items:null, itemsLoading:false, owned:null, itemsPts:0,
           itemSel:'', itemBusy:null,
           /* v4 §6 首通奖励状态（RW）：rewardsClaimed=已领 key 表
              {stake:1,challenge:id,cc:lv,deck:id,pure,drop:n}；rewardsProgress=
              首通可领池 {got,total,left}（total 动态，不写死）；rewardsAnon=
              未登录/拉取失败（全部按未领取显示但不显示具体积分）；
              rewardsDone=至少拉过一次（chips 未到数据前不渲染，加载完重绘）。
              进开局页懒加载一次，终局回开局页强制刷新（首通会变化）。 */
           rewardsClaimed:null, rewardsProgress:null, rewardsAnon:false,
           rewardsDone:false, rewardsLoading:false, rewardsTries:0, rewardsWait:false,
           /* v4 §9 多阶段 Boss：本关是否已出/弃过牌（前端展示口径，决定
              「放弃阶段」按钮显隐；权威判定在服务端 boss_phase_skip）。
              bossTouchDepth 换关自动复位。 */
           bossTouched:false, bossTouchDepth:0, runConfOpen:false,
           /* 排行榜：depth=最深抵达 / hand=最高伤害 / cc=危机合约 / stake=赌注 /
              chal=挑战；分榜缓存避免首屏重拉 */
           lbTab:'depth',
           lbCache:{depth:null,hand:null,cc:null,stake:null,chal:null},
           hlRow:null, hlDetail:null,
           /* P6-5 dex 首屏：boot 尚未拿到通行证时重试几次，避免个人战绩缺席 */
           dexTries:0, dexWait:false };
/* 动效队列：gen 计数作废机制（mines MN_FX 同款）——重建/切视图/新回包作废在途动画 */
var RG_FX = { t:[], gen:0 };
function rgFxClear(){ RG_FX.t.forEach(clearTimeout); RG_FX.t=[]; RG_FX.gen++; }
try{ RG.deckSel=localStorage.getItem('gq-rogue-deck')||'normal'; }catch(e){}
try{ RG.stakeSel=localStorage.getItem('gq-rogue-stake')||'white'; }catch(e){}
try{ RG.challengeSel=localStorage.getItem('gq-rogue-challenge')||''; }catch(e){}
try{
  var rgccSel=JSON.parse(localStorage.getItem('gq-rogue-cc')||'null');
  if(rgccSel&&typeof rgccSel==='object')
    RG.ccSel={debuffs:(Array.isArray(rgccSel.debuffs)?rgccSel.debuffs:[]).slice(),
              buffs:(Array.isArray(rgccSel.buffs)?rgccSel.buffs:[]).slice(),
              specialty:String(rgccSel.specialty||'')};
}catch(e){}
try{ RG.itemSel=localStorage.getItem('gq-rogue-item')||''; }catch(e){}
function rgFxAt(fn,ms){ RG_FX.t.push(setTimeout(fn,ms)); }
function rgReduce(){
  return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
}
function rgSave(){ try{ localStorage.setItem('gq-rogue-live', JSON.stringify({token:RG.token})); }catch(e){} }
function rgClear(){ try{ localStorage.removeItem('gq-rogue-live'); }catch(e){} }
function rgMsg(msg,isErr){ roomStatus('rgStatus',msg,isErr); }

/* ---------- API 层：形状与 §5 契约一一对应 ----------
 * play  → {score, handType, breakdown, state, blindCleared?, over?, gain?}
 * discard → {state}；shop → {state, shop?}；state(GET) → {state, shop?}
 * breakdown：[{kind:"hand"|"card"|"joker"|"held", ref, chips?, mult?, xmult?,
 *            after:{chips,mult,bp,score}}]（bp 缺省 10000，分数级乘区累积在 bp）
 * ref 语义（B.4）：card/held = 出牌序列 0 起下标；joker = 小丑槽槽位下标；hand = 牌型 type 串 */
function rgPost(path, body, cb){
  if(!LIVE){
    try{ MOCK(path, body||{}, cb); }
    catch(e){ cb({error:'本地 mock 出错：'+e.message}); }
    return;
  }
  /* 凭证与全站惯例一致（gomokuai.js:148 同款）：body 里带 pass/sig，服务端 pass_id 验签 */
  var b = body || {};
  if (S.PASS && S.PASS.id) { b = Object.assign({}, b, { pass: S.PASS.id, sig: S.PASS.sig }); }
  apiPost('/api/rogue/'+path, b)
    .then(function(r){ return gjson(r); })
    .then(function(d){ cb(d && d.error ? String(d.error) : null, d); })
    .catch(function(e){ if(e && e.message==='gate') return; cb('连不上服务器，再试一次'); });
}
function rgGetState(token, cb){
  if(!LIVE){ MOCK('state', {token:token}, cb); return; }
  fetch('/api/rogue/state?token='+encodeURIComponent(token))
    .then(function(r){ return gjson(r); })
    .then(function(d){ cb(d && d.error ? String(d.error) : null, d); })
    .catch(function(e){ if(e && e.message==='gate') return; cb('连不上服务器，再试一次'); });
}

/* ==================================================================
 * MOCK（LIVE=false 时驱动全流程的样例回包；形状与 §5 完全一致）
 * 覆盖：开局 / 出牌（含 breakdown 逐事件）/ 弃牌 / 过关进商店（shop 走 GET state 拉取，
 *       与真接口同路径）/ 买小丑 / 升级牌型 / 重掷 / cashout（ante3 → 无尽层 + gain）/
 *       手数耗尽终局 / 断线恢复。
 * 小丑池取 data/rogue_jokers.json 的 6 张真实条目（id/sticker/cost/name/desc 逐字）；
 * 触发只实现 static / hand_contains / growth / scaler 的演示级子集——权威结算在 P2 服务端。
 * ================================================================== */
var MOCK_POOL = [
  { id:'rg_jolly',      sticker:'63', cost:3, trigger:'hand_contains', cond:'pair', ops:[['mult',8]],
    eff:{trigger:'hand_contains', cond:'pair', ops:[['mult',8]]},
    name:'红翼双子',   desc:'手牌含对子 +8 倍率——双子一起上，气氛就到位' },
  { id:'rg_sly',        sticker:'07', cost:3, trigger:'hand_contains', cond:'pair', ops:[['chips',50]],
    eff:{trigger:'hand_contains', cond:'pair', ops:[['chips',50]]},
    name:'哭哭3',      desc:'手牌含对子 +50 筹码' },
  { id:'rg_zany',       sticker:'19', cost:4, trigger:'hand_contains', cond:'trips', ops:[['mult',12]],
    eff:{trigger:'hand_contains', cond:'trips', ops:[['mult',12]]},
    name:'三连自信',   desc:'手牌含三条 +12 倍率' },
  { id:'rg_cavendish',  sticker:'42', cost:4, trigger:'static', ops:[['xmult',3]],
    eff:{trigger:'static', ops:[['xmult',3]]},
    name:'白金天使',   desc:'×3 倍率；每关结束 1/1000 自毁——头顶光环，背地里不知道有没有小号' },
  { id:'rg_ice_cream',  sticker:'36', cost:5, trigger:'static', ops:[['chips',100]],
    growth:[{on:'hand_played', op:['chips',-5]}],
    eff:{trigger:'static', ops:[['chips',100]], growth:[{on:'hand_played', op:['chips',-5]}]},
    name:'摸摸',       desc:'+100 筹码；每打一手 -5——安慰额度，用一次少一次' },
  { id:'rg_banner',     sticker:'24', cost:5, trigger:'scaler', key:'discards_left', ops:[['chips',30]],
    eff:{trigger:'scaler', key:'discards_left', ops:[['chips',30]]},
    name:'下班班',     desc:'每剩 1 次弃牌 +30 筹码——人走了，群还亮着' }
];
/* 牌型基础表（§0 冻结真实值）：高牌 5×1 … 同花顺 100×8（键与服务端 rogue_core 一致） */
var MOCK_BASE = { high_card:[5,1], pair:[10,2], two_pair:[20,2], trips:[30,3], straight:[30,4],
                  flush:[35,4], full_house:[40,4], quads:[60,7], straight_flush:[100,8],
                  five_of_a_kind:[120,12], flush_house:[140,14], flush_five:[160,16] };
var MOCK_TYPES = ['high_card','pair','two_pair','trips','straight','flush','full_house','quads','straight_flush','five_of_a_kind','flush_house','flush_five'];
var TYPE_CN = { high_card:'高牌', pair:'对子', two_pair:'两对', trips:'三条', straight:'顺子',
                flush:'同花', full_house:'葫芦', quads:'四条', straight_flush:'同花顺',
                five_of_a_kind:'五条', flush_house:'同花葫芦', flush_five:'同花五条' };
var CURVE = [[300,450,600],[800,1200,1600],[2000,3000,4000],[5000,7500,10000],[11000,16500,22000],[20000,30000,40000],[35000,52500,70000],[50000,75000,100000]]; /* B8 八章真实表 */
var BLIND_CN = ['小盲注','大盲注','Boss 盲注'];
/* P7-2 mock Boss 词条（离线演示的显示数据；权威抽取与生效都在服务端 seed 派生） */
var MOCK_BOSSES = [
  {id:'the_eye',     name:'The Eye',     desc:'本关每种牌型只能打一次',           effect:'eye',     param:{}},
  {id:'the_mouth',   name:'The Mouth',   desc:'本关只许打一种牌型（第一手定死）', effect:'mouth',   param:{}},
  {id:'the_psychic', name:'The Psychic', desc:'必须打满 5 张牌',                  effect:'psychic', param:{}},
  {id:'the_arm',     name:'The Arm',     desc:'打出的牌型本手降 1 级计分',        effect:'arm',     param:{}},
  {id:'the_flint',   name:'The Flint',   desc:'本关基础筹码与倍率减半',           effect:'flint',   param:{}},
  {id:'the_water',   name:'The Water',   desc:'本关 0 次弃牌',                    effect:'water',   param:{}},
  {id:'the_manacle', name:'The Manacle', desc:'本关手牌上限 -1',                  effect:'manacle', param:{}},
  {id:'the_wall',    name:'The Wall',    desc:'血量 4× 基础（Boss 默认 2×）',     effect:'hp',      param:{hp_mult:4}},
  {id:'the_needle',  name:'The Needle',  desc:'只有 1 次出牌（血量 1× 基础）',    effect:'hp',      param:{hp_mult:1,hands:1}},
  {id:'the_tooth',   name:'The Tooth',   desc:'每打出 1 张牌 -$1',                effect:'tooth',   param:{}}
];
function mkBoss(ante){ return MOCK_BOSSES[(ante-1)%MOCK_BOSSES.length]; }
/* P7-1 标签（离线演示数据；权威池在 data/rogue_tags.json，抽取与生效都在服务端） */
var MOCK_TAGS = [
  {id:'investment', name:'投资', desc:'击败 Boss 后 +$25',           effect:'money_boss',  param:{money:25}, icon:'💰'},
  {id:'coupon',     name:'优惠券', desc:'下一家店所有小丑免费',       effect:'shop_free',   param:{},         icon:'🎟'},
  {id:'juggler',    name:'杂耍', desc:'下一关手牌 +3（整关有效）',     effect:'hand_size',   param:{amount:3}, icon:'🃏'},
  {id:'d6',         name:'D6', desc:'下一家店重掷从 $0 起（每次仍 +$1）', effect:'reroll_free', param:{},       icon:'⚄'},
  {id:'orbital',    name:'轨道', desc:'随机牌型升 3 级（+30 筹码 +3 倍率）', effect:'hand_level', param:{chips:30,mult:3}, icon:'🪐'},
  {id:'economy',    name:'经济', desc:'钱翻倍，上限 $40',              effect:'money_double', param:{cap:40},  icon:'💵'},
  {id:'double',     name:'双倍', desc:'下一个获得的标签额外再抽一个',   effect:'double_tag',  param:{},         icon:'⧉'},
  {id:'speed',      name:'速度', desc:'本局每跳过 1 关 +$5（至少 $5）',  effect:'money_speed', param:{per:5,min:5}, icon:'»'}
];
function mkTagTake(st,effect){
  for(var i=0;i<st.tags.length;i++)
    if(st.tags[i].effect===effect){ var t=st.tags[i]; st.tags.splice(i,1); return t; }
  return null;
}
function mkTagGain(st){
  var t=MOCK_TAGS[Math.floor(Math.random()*MOCK_TAGS.length)];
  st.tags.push(t);
  if(t.effect==='hand_level'){
    var ht=MOCK_TYPES[Math.floor(Math.random()*MOCK_TYPES.length)];
    st.handLevels[ht].chips+=(t.param&&t.param.chips)||30;
    st.handLevels[ht].mult+=(t.param&&t.param.mult)||3;
  } else if(t.effect==='money_double'){
    st.money=Math.max(st.money,Math.min(st.money*2,t.param.cap));
  } else if(t.effect==='money_speed'){
    var per=(t.param&&t.param.per)||5, mn=(t.param&&t.param.min)||5;
    st.money+=Math.max(mn,per*(st.skipCount||0));
  } else if(t.effect==='double_tag') st.doubleTag=true;
  return t;
}

var MS = null;   /* mock 会话：{st, shop, deck, earned} */
function mkDeck(){
  var d=[], r, s;
  for(r=2;r<=14;r++) for(s=0;s<4;s++) d.push({r:r,s:s});
  for(r=d.length-1;r>0;r--){ var j=Math.floor(Math.random()*(r+1)), t=d[r]; d[r]=d[j]; d[j]=t; }
  return d;
}
function mkLevels(){
  var o={}; MOCK_TYPES.forEach(function(t){ o[t]={chips:MOCK_BASE[t][0],mult:MOCK_BASE[t][1]}; });
  return o;
}
function mkBlindReq(ante,blindNo){
  if(ante<=8) return CURVE[ante-1][blindNo];
  var base=Math.round(50000*Math.pow(2.5,ante-8));
  return Math.round(base*(1+blindNo*0.5));
}
function mkBlindReward(ante,blindNo){ return [3,4,ante%8===0?8:5][blindNo]; }
function mkDepth(ante,blindNo){ return (ante-1)*3+blindNo+1; }
function mkShop(st){
  /* P7-1：进店消费优惠券/D6 标签（与 rogue_core._open_shop 同口径） */
  var free=!!mkTagTake(st,'shop_free');
  var reroll=5;
  if(mkTagTake(st,'reroll_free')) reroll=0;
  var owned={}; st.jokers.forEach(function(j){ owned[j.id]=1; });
  var pool=MOCK_POOL.filter(function(j){ return !owned[j.id]; }).sort(function(){ return Math.random()-0.5; });
  var up={}; MOCK_TYPES.forEach(function(t){ up[t]=6; });
  return { jokers:pool.slice(0,2), rerollCost:reroll, upgradeCost:up,
           free:free, gain:MS.lastGain||{base:0,hands:0,interest:0,total:0} };
}
function mkSellV(j){ return Math.max(1, Math.floor((j.cost||2)/2)); }   /* 卖价=半价向下最低 $1 */
function mkJoker(card){
  var j={uid:'u'+Math.floor(Math.random()*1e6), id:card.id, sticker:card.sticker,
         name:card.name, desc:card.desc, eff:card.eff||null};
  if(card.growth) j.g=card.growth.map(function(){ return 0; });   /* growth 计数器实例私有，0 起 */
  return j;
}
/* deckMx（P6 契约）：4 行 ×13 列，行=花色 s0..3、列=点数 r−2，只聚合牌堆未摸的牌 */
function mkDeckMx(deck){
  var mx=[0,1,2,3].map(function(){ return [0,0,0,0,0,0,0,0,0,0,0,0,0]; });
  deck.forEach(function(c){ mx[c.s][c.r-2]++; });
  return mx;
}
function mockNew(cb){
  var deck=mkDeck();
  var st={ token:'mock-'+Date.now(), phase:'blind', ante:1, endless:false, blindNo:0,
           blindName:BLIND_CN[0], blindReq:mkBlindReq(1,0), BlindReward:mkBlindReward(1,0), roundScore:0, money:4,
           hands:4, discards:3, hand:deck.splice(0,8), jokers:[], handLevels:mkLevels(),
           deckLeft:deck.length, depth:1,
           handTypeCounts:{}, curTarget:{handType:'pair', rank:10},
           boss:null, blindTypes:[], canSkip:true,
           tags:[], skipCount:0, blindTouched:false, handBonus:0, doubleTag:false,
           deckMx:mkDeckMx(deck) };
  MS={st:st, shop:null, deck:deck, earned:0, dexOwned:[], lastGain:null};
  cb(null,{token:st.token, state:st});
}
function mockDraw(){
  var st=MS.st, want=8+(st.handBonus||0);
  while(st.hand.length<want && MS.deck.length) st.hand.push(MS.deck.shift());
  st.deckLeft=MS.deck.length;
  st.deckMx=mkDeckMx(MS.deck);
}
/* 牌型判定（mock 演示级；权威判定在服务端）：返回 {type, scoring:[卡...]}，scoring 保持打出序 */
function mockDetect(cards){
  var n=cards.length, cnt={}, i;
  for(i=0;i<n;i++) cnt[cards[i].r]=(cnt[cards[i].r]||0)+1;
  var sizes=Object.keys(cnt).map(function(k){ return cnt[k]; }).sort(function(a,b){ return b-a; });
  var flush=n===5 && cards.every(function(c){ return c.s===cards[0].s; });
  var straight=false;
  if(n===5 && Object.keys(cnt).length===5){
    var rs=cards.map(function(c){ return c.r; }).sort(function(a,b){ return a-b; });
    if(rs[4]-rs[0]===4) straight=true;
    if(rs.join()==='2,3,4,5,14') straight=true;   /* A2345 */
  }
  function group(size){
    var rks=Object.keys(cnt).filter(function(k){ return cnt[k]===size; }).map(Number);
    return cards.filter(function(c){ return rks.indexOf(c.r)>=0; });
  }
  if(straight&&flush) return {type:'straight_flush', scoring:cards.slice()};
  if(sizes[0]===4)    return {type:'quads',         scoring:group(4)};
  if(sizes[0]===3&&sizes[1]===2) return {type:'full_house', scoring:cards.slice()};
  if(flush)           return {type:'flush',         scoring:cards.slice()};
  if(straight)        return {type:'straight',      scoring:cards.slice()};
  if(sizes[0]===3)    return {type:'trips',         scoring:group(3)};
  if(sizes[0]===2&&sizes[1]===2) return {type:'two_pair', scoring:group(2)};
  if(sizes[0]===2)    return {type:'pair',          scoring:group(2)};
  var top=cards.slice().sort(function(a,b){ return b.r-a.r; })[0];
  return {type:'high_card', scoring:[top]};
}
/* hand_contains 的包含关系（Balatro 口径：含对子 = 两对/三条/葫芦/四条也算） */
var MOCK_CONTAIN = { pair:['pair','two_pair','trips','full_house','quads'],
                     two_pair:['two_pair','full_house'], trips:['trips','full_house'],
                     straight:['straight','straight_flush'], flush:['flush','straight_flush'],
                     full_house:['full_house'], quads:['quads'], straight_flush:['straight_flush'] };
/* mock 出牌结算：产出 §5 形状的 breakdown（hand → card 左→右 → joker 左→右）。
 * P6.9：与服务端 _resolve_cards 同口径——出牌序 = 发送序（= 理牌显示序，左→右），
 * ref 即显示下标直用，不再重排。 */
function mockPlay(cards, cb){
  var st=MS.st;
  var ordered=cards.map(function(c){
    var i=st.hand.findIndex(function(h){ return h.r===c.r&&h.s===c.s; });
    return i>=0 ? st.hand[i] : c;
  });
  ordered.forEach(function(c){
    var i=st.hand.findIndex(function(h){ return h.r===c.r&&h.s===c.s; });
    if(i>=0) st.hand.splice(i,1);
  });
  var det=mockDetect(ordered), lv=st.handLevels[det.type];
  var chips=lv.chips, mult=lv.mult;
  var bd=[{kind:'hand', ref:det.type, chips:lv.chips, mult:lv.mult, after:{chips:chips,mult:mult}}];
  det.scoring.forEach(function(c){
    var face=c.r===14?11:(c.r>10?10:c.r);
    chips+=face;
    bd.push({kind:'card', ref:ordered.indexOf(c), chips:face, after:{chips:chips,mult:mult}});
  });
  /* 小丑槽左→右（演示级触发，按 eff 词表；growth 现值 clamp ≥0，见 §5 语义 pin） */
  st.jokers.forEach(function(j,idx){
    var pool=MOCK_POOL.filter(function(p){ return p.id===j.id; })[0];
    if(!pool) return;
    var ev=null;
    if(pool.trigger==='hand_contains' && MOCK_CONTAIN[pool.cond].indexOf(det.type)>=0){
      var op=pool.ops[0];
      if(op[0]==='chips') chips+=op[1]; else mult+=op[1];
      ev={kind:'joker', ref:idx, after:null};
      ev[op[0]]=op[1];
    } else if(pool.trigger==='static'){
      pool.ops.forEach(function(op){
        if(op[0]==='chips') chips+=op[1];
        else if(op[0]==='mult') mult+=op[1];
        else if(op[0]==='xmult') mult*=op[1];
      });
      ev={kind:'joker', ref:idx, after:null};
      ev[pool.ops[0][0]]=pool.ops[0][1];
    } else if(pool.trigger==='scaler'){
      var units=pool.key==='discards_left'?st.discards:0;
      if(units>0){ chips+=pool.ops[0][1]*units;
        ev={kind:'joker', ref:idx, chips:pool.ops[0][1]*units, after:null}; }
    }
    /* growth 现值贡献（无 trigger 的纯成长卡也吃）：Σg clamp 到 static 同 kind 之和 */
    if(pool.growth){
      var gv=(j.g&&j.g[0])||0, base=0;
      pool.ops.forEach(function(op){ if(op[0]==='chips') base+=op[1]; });
      var contrib=Math.max(gv, -base);            /* base+g ≥ 0（Ice Cream 衰到 0 为止） */
      if(contrib){ chips+=contrib;
        ev=ev||{kind:'joker', ref:idx, after:null};
        ev.chips=(ev.chips||0)+contrib; }
      j.g=[gv+pool.growth[0].op[1]];              /* 增长发生在计分之后，下一手才吃到 */
    }
    if(ev){ ev.after={chips:chips,mult:mult}; bd.push(ev); }
  });
  var score=chips*mult;                           /* 全整数（§5） */
  st.hands-=1;
  st.blindTouched=true;                           /* P7-1：本关已出牌，跳过不可用 */
  st.canSkip=false;
  st.roundScore+=score;
  mockDraw();
  var resp={score:score, handType:det.type, breakdown:bd, state:st};
  if(st.roundScore>=st.blindReq){
    resp.blindCleared=true;
    st.phase='shop';
    /* 2026-11-14 经济流重构：领钱再开商店——入账在进店前完成 */
    var gb=st.BlindReward;
    var gi=Math.min(5,Math.floor(st.money/5));
    MS.lastGain={base:gb,hands:st.hands,interest:gi,total:gb+st.hands+gi};
    st.money+=MS.lastGain.total;
    /* P7-1 投资：Boss 关结算 +$25/张 */
    if(st.blindNo===2){
      st.tags.forEach(function(t){ if(t.effect==='money_boss') st.money+=25; });
    }
    MS.shop=mkShop(st);
  } else if(st.hands<=0){
    resp.over=true;
    st.phase='over';
  }
  cb(null,resp);
}
function mockDiscard(cards, cb){
  var st=MS.st;
  cards.forEach(function(c){
    var i=st.hand.findIndex(function(h){ return h.r===c.r&&h.s===c.s; });
    if(i>=0) st.hand.splice(i,1);
  });
  st.discards-=1;
  st.blindTouched=true;                           /* P7-1：本关已弃牌，跳过不可用 */
  st.canSkip=false;
  mockDraw();
  cb(null,{state:st});
}
function mockShop(action, arg, cb){
  var st=MS.st, sh=MS.shop, msg=null;
  if(action==='buy'){
    var card=sh.jokers.filter(function(j){ return j.id===arg; })[0];
    var cost=card?(sh.free?0:card.cost):0;
    if(!card) msg='这件已经卖出去了';
    else if(st.jokers.length>=(Number(st.jokerCap)||5)&&card.ed!=='negative') msg='小丑槽已满';
    else if(st.money<cost) msg='钱不够';
    else{
      st.money-=cost;
      st.jokers.push(mkJoker(card));
      if(MS.dexOwned.indexOf(card.id)<0) MS.dexOwned.push(card.id);   /* 收藏=买过即解锁 */
      sh.jokers=sh.jokers.filter(function(j){ return j.id!==arg; });
    }
  } else if(action==='upgrade'){
    var cost=sh.upgradeCost[arg];
    if(!cost) msg='没有这个牌型';
    else if(st.money<cost) msg='钱不够';
    else{
      st.money-=cost;
      st.handLevels[arg].chips+=10; st.handLevels[arg].mult+=1;
      sh.upgradeCost[arg]=cost+2;                 /* $6 起每级 +$2（§0 冻结） */
    }
  } else if(action==='reroll'){
    if(st.money<sh.rerollCost) msg='钱不够';
    else{
      st.money-=sh.rerollCost;
      sh.rerollCost+=1;                           /* $5 起每次 +$1（§0 冻结） */
      var owned={}; st.jokers.forEach(function(j){ owned[j.id]=1; });
      sh.jokers=MOCK_POOL.filter(function(j){ return !owned[j.id]; })
        .sort(function(){ return Math.random()-0.5; }).slice(0,2);
    }
  } else if(action==='sell'){
    var si=st.jokers.findIndex(function(j){ return j.uid===arg; });
    if(si<0){ cb({error:'没有这张小丑'}); return; }
    st.money+=mkSellV(st.jokers[si]);
    st.jokers.splice(si,1);
  } else if(action==='next'||action==='cashout'){
    var gain=0;
    if(st.ante===8 && st.blindNo===2){ st.endless=true; gain=25; }  /* 八章通关一次性 +25（B8） */
    else if(st.endless){ gain=10; }                                  /* 无尽层每层 +10 */
    else gain=5;                                                     /* 每过一关 +5 */
    if(st.blindNo<2) st.blindNo+=1;
    else { st.ante+=1; st.blindNo=0; }
    st.depth=Math.max(st.depth, mkDepth(st.ante,st.blindNo));
    st.phase='blind'; st.roundScore=0; st.hands=4; st.discards=3;
    st.discardsUsed=0; st.blindTouched=false;
    st.blindName=BLIND_CN[st.blindNo];
    st.blindReq=mkBlindReq(st.ante,st.blindNo);
    st.BlindReward=mkBlindReward(st.ante,st.blindNo);
    st.boss=(st.blindNo===2)?mkBoss(st.ante):null;   /* P7-2：词条只挂 Boss 关 */
  st.bossNext=(st.blindNo!==2)?mkBoss(st.ante):null;   /* 2026-11-16：进 Ante 即预告 */
    st.canSkip=st.blindNo!==2; st.blindTypes=[];
    /* P7-1 杂耍：下一关手牌 +3（整关有效，再下一关清零） */
    st.handBonus=0;
    if(mkTagTake(st,'hand_size')) st.handBonus=3;
    MS.deck=mkDeck(); st.hand=MS.deck.splice(0,8+st.handBonus); st.deckLeft=MS.deck.length;
    st.deckMx=mkDeckMx(MS.deck);
    MS.shop=null;
    MS.earned+=gain;
    cb(null,{state:st, gain:gain});               /* B.7.3：cashout 回包带 gain */
    return;
  }
  cb(msg?{error:msg}:null, {state:st, shop:sh});
}
/* P7-1 mock 跳过：不结算不拿钱，抽标签（双倍额外再抽）后直接推进盲注 */
function mockSkip(cb){
  var st=MS.st;
  if(st.phase!=='blind'){ cb({error:'当前不在盲注阶段'}); return; }
  if(st.blindNo===2){ cb({error:'Boss 盲注不能跳过'}); return; }
  if(st.blindTouched){ cb({error:'本关已经出过牌或弃过牌，不能跳过'}); return; }
  var skipped={ante:st.ante, blindNo:st.blindNo, blindIndex:st.depth};
  st.skipCount=(st.skipCount||0)+1;
  var was=!!st.doubleTag;
  if(was) st.doubleTag=false;
  var gained=[mkTagGain(st)];
  if(was) gained.push(mkTagGain(st));
  if(st.blindNo<2) st.blindNo+=1;
  else { st.ante+=1; st.blindNo=0; }
  st.depth=Math.max(st.depth, mkDepth(st.ante,st.blindNo));
  st.phase='blind'; st.roundScore=0; st.hands=4; st.discards=3;
  st.discardsUsed=0; st.blindTouched=false;
  st.blindName=BLIND_CN[st.blindNo];
  st.blindReq=mkBlindReq(st.ante,st.blindNo);
  st.BlindReward=mkBlindReward(st.ante,st.blindNo);
  st.boss=(st.blindNo===2)?mkBoss(st.ante):null;
  st.bossNext=(st.blindNo!==2)?mkBoss(st.ante):null;
  st.canSkip=st.blindNo!==2; st.blindTypes=[];
  st.handBonus=0;
  if(mkTagTake(st,'hand_size')) st.handBonus=3;
  MS.deck=mkDeck(); st.hand=MS.deck.splice(0,8+st.handBonus); st.deckLeft=MS.deck.length;
  st.deckMx=mkDeckMx(MS.deck);
  MS.shop=null;
  cb(null,{state:st, gained:gained, skipped:skipped});
}
/* mock 图鉴目录：6 张真条目 + 45 张占位（联调后由服务端 all 下发 51 张真身） */
function mkMockDexAll(){
  var all=MOCK_POOL.map(function(j){
    return {id:j.id, sticker:j.sticker, name:j.name, desc:j.desc}; });
  for(var i=all.length;i<51;i++)
    all.push({id:'rg_mock'+i, sticker:String((i*7)%75+1),
              name:'占位小丑·'+i, desc:'（本地 mock 占位条目，联调后由服务端下发真名）'});
  return all;
}
/* mock 道具商城（离线预览演示数据；形状与真实 /api/rogue/items 回包一致） */
var MOCK_ITEMS = [
  { id:'item_recycle_bag',  name:'回收购物袋', desc:'本局第一次卖小丑时，额外多拿 $8（卖价照常结算，额外部分只发一次）',
    icon:'♻', rarity:'common', price:100, droppable:true, kind:'item' },
  { id:'item_extra_discard',name:'备用计划', desc:'本局每次弃牌机会 +1（基础 3 → 4，每关重算）',
    icon:'📋', rarity:'common', price:80, droppable:true, kind:'item' },
  { id:'item_free_reroll',  name:'免费重掷券', desc:'本局第一次商店重掷免费（不推高重掷价；与危机合约的免费重掷各自独立计数）',
    icon:'🎟', rarity:'common', price:100, droppable:true, kind:'item' },
  { id:'item_random_common',name:'路人小丑', desc:'开局随机获得 1 张 Common 小丑（从本局小丑池抽，占正常槽位；槽满/池空则浪费）',
    icon:'🃏', rarity:'uncommon', price:150, droppable:true, kind:'item' },
  { id:'item_hand_size',    name:'手牌夹', desc:'本局手牌上限 +1（基础 8 → 9，只影响携带的这一局）',
    icon:'🗂', rarity:'uncommon', price:180, droppable:false, kind:'item' },
];
var MOCK_OWNED = {'item_extra_discard':1, 'item_free_reroll':2};
var MOCK_PTS = 320;
function MOCK(path, body, cb){
  if(path==='dex'){                             /* P6 契约：POST /api/rogue/dex，局外可用 */
    cb(null,{ dex:MS?MS.dexOwned.slice():[],
              all:mkMockDexAll(),
              me:{bestDepth:MS?MS.st.depth:3} });   /* 局外无会话给演示值，验证首屏战绩行 */
    return;
  }
  if(path==='items'){                           /* ITEM 道具商城（离线预览演示值） */
    cb(null,{ items:MOCK_ITEMS.slice(),
              owned:{'item_extra_discard':1,'item_free_reroll':2},
              pts:320 });
    return;
  }
  if(path==='items/buy'){
    var d=null;
    for(var mi=0;mi<MOCK_ITEMS.length;mi++)
      if(String(MOCK_ITEMS[mi].id)===String((body||{}).id)) d=MOCK_ITEMS[mi];
    if(!d){ cb({error:'未知道具'}); return; }
    var own=MOCK_OWNED, cur=own[d.id]||0;
    if(cur>=9){ cb({error:'「'+d.name+'」库存已满（每种最多 9 个）'}); return; }
    if(MOCK_PTS<d.price){ cb({error:'积分不够：买「'+d.name+'」要 '+d.price+' 分，你还有 '+MOCK_PTS+' 分'}); return; }
    MOCK_PTS-=d.price; own[d.id]=cur+1;
    cb(null,{ id:d.id, count:own[d.id], owned:Object.assign({},own), pts:MOCK_PTS });
    return;
  }
  if(path==='new'){ mockNew(cb); return; }
  if(!MS || !body || body.token!==MS.st.token){ cb({error:'会话已过期，重新开一局'}); return; }
  if(path==='play'){
    var cards=(body.cards||[]);
    if(!cards.length || cards.length>5){ cb({error:'每手出 1～5 张'}); return; }
    if(MS.st.hands<=0){ cb({error:'出牌手数已用完'}); return; }
    mockPlay(cards,cb); return;
  }
  if(path==='discard'){
    var dc=(body.cards||[]);
    if(!dc.length || dc.length>5){ cb({error:'一次弃 1～5 张'}); return; }
    if(MS.st.discards<=0){ cb({error:'弃牌次数已用完'}); return; }
    mockDiscard(dc,cb); return;
  }
  if(path==='skip'){ mockSkip(cb); return; }
  if(path==='reroll_boss'){
    /* 离线预览同口径：$15 起每次 +$10、每 Ante 2 次 */
    if(MS.st.blindNo!==2){ cb({error:'只有 Boss 关可以重骰 Boss'}); return; }
    var used0=MS.st.bossRerolls||0;
    if(used0>=2){ cb({error:'本 Ante 只能重骰 2 次，已经用完了'}); return; }
    var cost0=15+10*used0;
    if(MS.st.money<cost0){ cb({error:'钱不够：重骰 Boss 要 $'+cost0}); return; }
    MS.st.money-=cost0; MS.st.bossRerolls=used0+1;
    MS.st.boss=mkBoss((MS.st.ante||1)+MS.st.bossRerolls);
    MS.st.bossReroll={cost:15+10*MS.st.bossRerolls,left:2-MS.st.bossRerolls,can:MS.st.bossRerolls<2};
    cb(null,{state:MS.st}); return;
  }
  if(path==='shop'){ mockShop(body.action, body.arg, cb); return; }
  if(path==='state'){
    var d={state:MS.st};
    if(MS.st.phase==='shop') d.shop=MS.shop;
    cb(null,d); return;
  }
  cb({error:'未知动作'});
}

/* ==================================================================
 * 渲染（附录 B.2 三区布局；全中文；触控目标 ≥44px；无 hover 依赖）
 * ================================================================== */
function rgSuitChar(s){ return ['♠','♥','♣','♦'][s]; }
var RG_SUIT_CN = ['摸鱼','电动','复读','下班'];   /* P6-0 花色定稿：hover tooltip 用 */
function rgRed(s){ return s===1||s===3; }
function rgRankTxt(r){ return r===14?'A':(r===13?'K':(r===12?'Q':(r===11?'J':String(r)))); }
function rgChipVal(r){ return r<=10?r:(r<=13?10:11); }   /* §0 牌面筹码 */
/* P7-3：星球卡逐型升级步长不同（对子 +15、同花顺 +40…），等级号由服务端
   handLevelNums 权威下发；老回包/老快照没有该字段才退回「+10 一级」反推。 */
function rgLevelOf(st,t){
  var nums=st&&st.handLevelNums;
  if(nums&&nums[t]) return Number(nums[t]);
  var lv=st&&st.handLevels&&st.handLevels[t];
  return rgLevelNum(t,lv?lv.chips:0);
}
function rgCardKey(c){ return (c&&c.fd)?'fd':(c.r*4+c.s); } /* B8：面朝下无点数 */
/* P7-4：增强/版本/蜡封定义与角标文案（state.edefs 服务端权威；缺省空） */
var RG_ENH_ICON = { bonus:'+', mult:'×', wild:'W', glass:'◇', steel:'▣',
                    stone:'石', gold:'$', lucky:'?' };
var RG_ENH_NAME = { bonus:'加成', mult:'倍率', wild:'万能', glass:'玻璃',
                    steel:'钢铁', stone:'石头', gold:'黄金', lucky:'幸运' };
var RG_SEAL_TXT = { gold:'金', red:'红', blue:'蓝', purple:'紫' };
var RG_ED_TXT = { foil:'箔', holo:'全息', poly:'多彩', negative:'负片' };
function rgEDef(kind,id){
  var e=(RG.st&&RG.st.edefs)||{}, d=(e[kind]||{})[id];
  return d||null;
}
function rgEDefName(kind,id){
  var d=rgEDef(kind,id);
  if(d) return d.name||id;
  var fb=kind==='enhancements'?RG_ENH_NAME:(kind==='seals'?RG_SEAL_TXT:RG_ED_TXT);
  return fb[id]||id;
}
function rgEnhIcon(c){ return (c&&c.enh&&(RG_ENH_ICON[c.enh]||(rgEDef('enhancements',c.enh)||{}).icon))||''; }
function rgCardTip(c){
  var stone=!!(c&&c.enh==='stone');
  var parts=[stone?'石头牌 · +50 筹码':('筹码 '+rgChipVal(c.r)+' · '+RG_SUIT_CN[c.s])];
  var d=c&&c.enh&&rgEDef('enhancements',c.enh);
  if(d) parts.push(d.name+(d.desc?('：'+d.desc):''));
  var sd=c&&c.seal&&rgEDef('seals',c.seal);
  if(sd) parts.push(sd.name+(sd.desc?('：'+sd.desc):''));
  var ed=c&&c.ed&&rgEDef('editions',c.ed);
  if(ed) parts.push(ed.name+(ed.desc?('：'+ed.desc):''));
  return parts.join(' · ');
}
function rgCardHtml(c,cls,extra){
  /* B8：面朝下的牌只渲染卡背（服务端只发 {fd:true}，点数/花色/角标全隐藏；
     照样能点选、照常由服务端计分）。Cerulean Bell 的强制选中牌加铃角标。 */
  if(c&&c.fd){
    return '<button type="button" class="'+cls+' rg2-cardback" '+(extra||'')
      +' aria-label="面朝下的牌"></button>';
  }
  /* v2：白牌是全场唯一实体——角标/大点数/花色/面值筹码，扇形由外层 .rg2-slot 提供。
     P7-4：增强左下达文字缩写、蜡封右上点、版本走整卡描边 + 右上角标；石头牌
     无点数花色（显示「石」+ 50 筹码）。 */
  var stone=!!(c&&c.enh==='stone'), enh=c&&c.enh, seal=c&&c.seal, ed=c&&c.ed,
      bell=!!(c&&c.bell);
  var rank=stone?'石':rgRankTxt(c.r), suit=stone?'◆':rgSuitChar(c.s);
  var chip=stone?50:rgChipVal(c.r);
  var badges='';
  if(enh) badges+='<span class="rg2-enh" aria-hidden="true">'+esc(rgEnhIcon(c))+'</span>';
  if(seal) badges+='<span class="rg2-seal rg2-seal-'+esc(seal)+'" aria-hidden="true"></span>';
  return '<button type="button" class="'+cls+(rgRed(c.s)&&!stone?' red':'')+' rg2-card'
    +(ed?(' rg2-ed-'+esc(ed)):'')+(enh?(' rg2-enh-'+esc(enh)):'')
    +(bell?' rg2-bell':'')+'" '+(extra||'')
    +' aria-label="'+esc(rank+' '+suit)+(bell?' · 被铃强制选中':'')
    +(enh?(' '+esc(rgEDefName('enhancements',enh))):'')
    +(seal?(' '+esc(rgEDefName('seals',seal))):'')
    +(ed?(' '+esc(rgEDefName('editions',ed))):'')+'">'
    +badges
    +(bell?'<span class="rg2-bellmark" aria-hidden="true">🔔</span>':'')
    +'<span class="rg2-corner">'+rank+'</span>'
    +'<b>'+rank+'</b><i>'+suit+'</i>'
    +'<span class="rg2-chip">'+chip+'</span></button>';
}
/* 扇形排布：中心最高、两端外倾；--i 供发牌 stagger 使用 */
function rg2Fan(i,n){
  var mid=(n-1)/2, d=mid?i-mid:0;
  var rot=(mid?(d/mid*7):0).toFixed(2);
  var lift=(mid?(Math.abs(d)/mid*7):0).toFixed(1);
  return '--rot:'+rot+'deg;--lift:'+lift+'px;--z:'+(20-Math.round(Math.abs(d)))+';--i:'+i+';';
}
function rg2DealKey(st){
  return (st.phase||'')+'|'+(st.depth||0)+'|'+(st.hands||0)+'|'+(st.discards||0)+'|'
    +(st.hand||[]).map(function(c){ return rgCardKey(c); }).join(',');
}
/* 选牌预览 = rgPreview 全确定性结果（2026-11-14 P7-3 用户反馈：预览要含小丑
   筹码/倍率，如 Odd Todd 的奇数牌筹码；chance/random 只进 notes 不计分）。
   出牌后仍由服务端 breakdown 逐事件滚动对账。 */
function rg2Pv(){
  if(!RG.st||!RG.sel.length||RG.st.phase!=='blind'||RG.useMode) return null;
  /* B8：选中集含面朝下的牌时不给预览（本地点数未知，算出来是假数字；
     权威结算仍在服务端，打出即翻面对账）。 */
  var hand=RG.st.hand||[];
  for(var fi=0;fi<RG.sel.length;fi++){
    var fc=hand[RG.sel[fi]];
    if(fc&&fc.fd) return null;
  }
  /* P7-3 用户反馈：预览要含确定性小丑筹码（card_scored 等）——rgPreview 全精确，
     chance/random 只进 notes 不计分；旧逻辑 rgPreviewBase 会漏小丑筹码。 */
  /* 2026-11-17 用户拍板：The Eye/Mouth 下打异型/重复牌型不再被拒，而是 0 分空过
     ——预览必须直接显示 0 分 + 原因，否则会先亮出真实分再变 0（服务端权威）。 */
  var voided=null;
  try{ voided=rgHandVoid(RG.st,rgSelIdxs()); }catch(e){ voided=null; }
  if(voided&&voided.why){
    return { handType:voided.htype, level:0, chips:0, mult:0, bp:10000, score:0,
             base:0, cardChips:0, jokerChips:0, notes:[], void:true, voidReason:voided.why };
  }
  try{ return rgPreview(RG.st,rgSelIdxs()); }
  catch(e){
    try{ return rgPreviewBase(RG.st,rgSelIdxs()); }catch(e2){ return null; }
  }
}
/* Boss 词条入口拒绝（P7-2）：选中组合被 The Eye/Mouth/Psychic 压制时返回
   文案（带词条名），否则 null。权威判定在服务端，这里只挡误操作+给提示。
   P7-3：塔罗选牌模式下的选中集不是出牌，不参与词条判定。
   C1：挑战 ban_hand_types 一并挡（牌型来自 rg2Pv 预览，与服务端同一判定语义）。 */
function rg2Blocked(){
  if(!RG.st||!RG.sel.length||RG.st.phase!=='blind'||RG.useMode) return null;
  var ch=RG.st.challenge;
  if(ch&&ch.rules&&ch.rules.ban_hand_types&&ch.rules.ban_hand_types.length){
    var pv=null;
    try{ pv=rg2Pv(); }catch(e){}
    if(pv&&ch.rules.ban_hand_types.indexOf(pv.handType)>=0)
      return '挑战「'+(ch.name||'本局')+'」禁用'+(TYPE_CN[pv.handType]||pv.handType);
  }
  try{ return rgBossBlocked(RG.st,rgSelIdxs()); }catch(e){ return null; }
}
function rgSticker(j){
  return 'stickers/'+esc(String(j.sticker).length<2?'0'+j.sticker:String(j.sticker))+'.webp';
}

/* ── P11 新牌信息层（全量小丑四档稀有度 / 成长现值 / 全局规则改写） ──
   数据源只有一处：state.jokers[].eff 与 shop.jokers[].eff 由服务端从
   rogue_jokers.json 展开（_eff_of 只排除 id/sticker/cost/name/desc/note），
   rarity、growth、xgrowth、scaler、flag 全在里面；图鉴 all[].rarity 由
   /api/rogue/dex 直接下发。前端不建第二份卡表，也不复算权威数值。 */
var RG_RARITY = {
  common:   {cn:'普通', en:'COMMON',   k:'c'},
  uncommon: {cn:'精良', en:'UNCOMMON', k:'u'},
  rare:     {cn:'稀有', en:'RARE',     k:'r'},
  legendary:{cn:'传奇', en:'LEGENDARY',k:'l'}
};
function rgRarity(j){
  var r=(j&&((j.eff&&j.eff.rarity)||j.rarity))||'common';
  return RG_RARITY[r]?r:'common';
}
function rgRarityCls(j){ return 'rg2-r-'+RG_RARITY[rgRarity(j)].k; }
function rgRarityTag(j){
  var r=RG_RARITY[rgRarity(j)];
  return '<span class="rg2-rarity '+rgRarityCls(j)+'">'+r.cn+'</span>';
}
/* 卡面现值角标：引擎已下发的 growth 计数 g[0] 是「当前累计贡献值」不是次数，
   单位按 growth[0].op[0] 映射（chips→筹 / mult→倍）；xgrowth / scaler 类不在
   卡面换算倍率（口径归服务端），只把本局计数写进气泡明细。 */
function rgJokerLive(j){
  if(!j) return null;
  var g=j.g||[], e=j.eff||{};
  if(g.length&&e.growth&&e.growth.length&&Number(g[0])){
    var v=Number(g[0])||0, unit=((e.growth[0].op||[])[0]==='chips')?'筹':'倍';
    return {txt:(v>0?'+':'')+v, unit:unit};
  }
  return null;
}
var RG_KEY2FIELD = {glass_broken:'glassBroken', joker_sold:'jokersSold',
  lucky_triggers:'luckyTriggers', planets_used:'planetsUsed', tarots_used:'tarotsUsed',
  packs_skipped:'packsSkipped', cards_removed:'cardsRemoved', rerolls:'rerolls',
  hands_played:'depth', cards_added:'cardsAdded'};
var RG_FIELD_CN = {glassBroken:'碎玻璃牌', jokersSold:'卖出小丑', luckyTriggers:'幸运触发',
  planetsUsed:'用过星球卡', tarotsUsed:'用过塔罗牌', packsSkipped:'跳过补充包',
  cardsRemoved:'永久移除牌', rerolls:'重掷次数', depth:'已打手数', cardsAdded:'牌组新增'};
function rgJokerCounter(j,st){
  var e=j.eff||{}, key=(e.xgrowth&&e.xgrowth.on)||((e.scaler||{}).key)||'';
  var f=RG_KEY2FIELD[key];
  if(!f||!st) return null;
  var n=Number(st[f])||0;
  return n?('本局 · '+esc(RG_FIELD_CN[f]||f)+' '+n):null;
}
/* 2026-11-15 用户实报「哭哭2 的指定点数在哪儿告诉我」：target 类小丑（哭哭2 /
   鲸鱼女仆）的目标由服务端 curTarget 每关 seed 派生，卡面与气泡必须直说现值。
   只在盲注阶段显示：进商店后 blindIndex 还没推进，此时 curTarget 是上一关的
   旧值，显示出来会误导买家；新目标进下一关时随 state 一起刷新。 */
function rgJokerTarget(j,st){
  var t=j&&j.eff&&j.eff.target;
  if(!t||!st||st.phase!=='blind') return null;
  var ct=st.curTarget, money=Number(t.money)||0;
  if(t.kind==='rank'){
    var r=(ct&&typeof ct==='object')?ct.rank:ct;
    if(r==null||r==='') return null;
    var rk=Number(r), rt=isFinite(rk)?rgRankTxt(rk):String(r);
    return {badge:'→'+rt, line:'本关目标：'+rt+'（弃掉每张 +$'+money+'）'};
  }
  if(t.kind==='hand_type'){
    var ht=(ct&&typeof ct==='object')?ct.handType:ct;
    if(!ht) return null;
    return {badge:'→'+(TYPE_CN[ht]||ht),
            line:'本关目标：'+(TYPE_CN[ht]||ht)+'（打出 +$'+money+'）'};
  }
  return null;
}
/* 全局规则改写：任一在场小丑带 flag 即改写本局规则。玩家此前只能从 desc 猜
   「为什么所有牌都算人头 / 概率翻倍」——这里集中列出来，仅生效时占位。 */
function rgRuleFlags(st){
  var out=[], seen={};
  (st.jokers||[]).forEach(function(j){
    var e=j.eff||{}, m=e.mod||{};
    function add(k,txt,icon){ if(!seen[k]){ seen[k]=1; out.push({k:k,txt:txt,icon:icon}); } }
    if(e.pareidolia) add('face','所有牌都算人头牌','♛');
    if(e.double_odds) add('odds','所有概率翻倍','⚂');
    if(e.four_fingers) add('ff','4 张也能凑同花 / 顺子','✋');
    if(e.smeared) add('sm','♥♦ 与 ♠♣ 各自同组','◑');
    if(e.shortcut) add('sc','顺子可以跳点','⇢');
    if(m.hand_size) add('hs','手牌上限 '+(m.hand_size>0?'+':'')+m.hand_size,'▤');
    if(m.hands) add('hd','每关出牌 '+(m.hands>0?'+':'')+m.hands,'▤');
    if(m.discards) add('ds','每关弃牌 '+(m.discards>0?'+':'')+m.discards,'▤');
  });
  return out;
}
function rgRulePanelHtml(st){
  var fl=rgRuleFlags(st);
  if(!fl.length) return '';
  return '<div class="rg2-panel rg2-rules" role="note"><div class="rg2-kicker">RULE · 本局规则改写</div>'
    +'<div class="rg2-rulelist">'+fl.map(function(f){
      return '<span class="rg2-ruleitem"><i aria-hidden="true">'+f.icon+'</i>'+esc(f.txt)+'</span>';
    }).join('')+'</div></div>';
}
/* 三系消耗品：星球 / 塔罗 / 幻灵各有独立视觉，幻灵不再借塔罗皮 */
function rgConsCls(c){ return (c&&c.kind==='planet')?'planet':((c&&c.kind==='spectral')?'spectral':'tarot'); }
/* Boss 词条按作用分类，避免只有一行红字显得像报错。
   B8：终局 Boss（Ante 8 与无尽层每 8 章，showdown=true）单独一类。 */
function rgBossKind(b){
  if(b&&b.showdown) return {cn:'终局 Boss',icon:'☠'};
  var e=(b&&b.effect)||'';
  if(/eye|mouth|psychic/.test(e)) return {cn:'出牌限制',icon:'⛔'};
  if(/debuff/.test(e)) return {cn:'牌面削弱',icon:'▽'};
  if(/arm|flint|water|manacle|tooth|hp/.test(e)) return {cn:'关卡强化',icon:'▲'};
  return {cn:'特殊规则',icon:'◆'};
}
function rgSortedHand(){ return rgHandEntries().map(function(e){ return e.c; }); }
/* B8 Cerulean Bell：强制选中的手牌下标（没有 = -1）；渲染时自动并入选中集、
   点击不可取消，出牌/弃牌都带着它（服务端同样强制，双保险）。 */
function rgBellIdx(st){
  var hand=(st&&st.hand)||[];
  for(var i=0;i<hand.length;i++) if(hand[i]&&hand[i].bell) return i;
  return -1;
}
/* 手牌显示序 + 原始下标（2026-11-15 用户实报：隐生复制出同点同花的 A♠ 后，
   rgCardKey=r*4+s 不再唯一，点一张 A 会选中全部 A♠，把两对推成葫芦被 The Mouth
   拒出）。选中集改为存原始手牌下标，服务端 cards 接受 int 下标，天然支持重复牌。
   B8：面朝下的牌没有点数/花色，排序时按 (0,0) 沉底，不打乱其余牌的相对序。 */
function rgHandEntries(){
  var arr=(RG.st&&RG.st.hand)?RG.st.hand:[];
  var out=arr.map(function(c,i){
    var c2=c&&c.fd?{r:0,s:0}:c;
    return {c:c,i:i,r:c2.r,s:c2.s};
  });
  return out.sort(function(a,b){
    return RG.sort==='rank' ? (b.r-a.r || a.s-b.s) : (a.s-b.s || b.r-a.r);
  });
}
function rgDots(n,max){
  var s=''; for(var i=0;i<max;i++) s+=(i<n?'●':'<i>○</i>'); return s;
}
function rgBarCls(pct){ return pct<50?' mint':(pct<80?' amber':' red'); }
/* v4 §9 多阶段 Boss 的血条比例：多阶段进行中（bossPhases≥2 且未放弃）按
   「已清段 + 当前段内进度」折算总比例；普通关照旧 roundScore/blindReq。 */
function rgBarPct(st){
  var n=Number(st&&st.bossPhases)||0;
  if(st&&st.blindNo===2&&n>=2&&!st.bossPhaseSkipped){
    var per=Math.ceil((Number(st.blindReq)||0)/n);
    var left=Math.max(0,Number(st.bossPhaseLeft)||0);
    var ph=Math.max(1,Number(st.bossPhase)||1);
    var cur=per>0?Math.max(0,Math.min(1,1-left/per)):0;
    return Math.min(100,Math.round(((ph-1)+cur)/n*100));
  }
  var req=Number(st&&st.blindReq)||0;
  if(req<=0) return 0;
  return Math.min(100,Math.round((Number(st.roundScore)||0)/req*100));
}
/* 分段血条覆盖层：已清段压暗 + 段间分隔线（n≥2 才画）。 */
function rgPhaseBarHtml(st){
  var n=Number(st&&st.bossPhases)||0;
  var ph=Math.max(1,Number(st&&st.bossPhase)||1);
  if(n<2) return '';
  var s='';
  if(ph>1) s+='<span class="rg2-phasedone" style="width:'
    +Math.min(100,Math.round((ph-1)/n*100))+'%"></span>';
  for(var i=1;i<n;i++)
    s+='<span class="rg2-phasesep" style="left:'+Math.round(i/n*100)+'%"></span>';
  return s;
}
/* T5-A：牌桌重绘的统一出口顺带刷新已打开的弹层——牌型一览等弹层读的是 RG.st
   现值，弹层开着时若发生任何重绘（商店买升级 / 出牌回包 / 过关进店），不刷新就会
   停留在旧快照上（用户实测「牌型一览 L4 40×5 vs 商店 50×6 差一档」的土壤）。
   弹层没开时 RG.modal 为空，rgPaintModal 直接空转，零开销。 */
function h_set(html){ $('rgHost').innerHTML=html; rgPaintModal(); }

/* ---------- P7-1 标签（持有条 / 获取弹层 / 跳过按钮） ---------- */
var RG_TAG_ICON = { money_boss:'$', shop_free:'%', hand_size:'+3', reroll_free:'D6',
                    hand_level:'Lv', money_double:'×2', double_tag:'⧉', money_speed:'»' };
function rgTagList(st){ return (st&&st.tags)||[]; }
function rgTagIcon(t){ return (t&&(t.icon||RG_TAG_ICON[t.effect]))||'#'; }
function rgTagAt(i){ return rgTagList(RG.st)[i]||null; }
function rgTagTipHtml(t){
  return '<b>'+esc(t.name)+'</b><span>'+esc(t.desc||'')+'</span>';
}
function rgTagBadgeHtml(t,i){
  return '<button type="button" class="rg2-tagbadge" data-rgtag="'+i+'" aria-label="'+esc(t.name)+'">'
    +'<span class="rg2-tagicon" aria-hidden="true">'+esc(rgTagIcon(t))+'</span>'
    +'<b>'+esc(t.name)+'</b></button>';
}
function rgTagsHtml(st,emptyHint){
  var tags=rgTagList(st);
  if(!tags.length) return emptyHint?'<span class="rg2-tagempty">'+esc(emptyHint)+'</span>':'';
  return tags.map(function(t,i){ return rgTagBadgeHtml(t,i); }).join('');
}
function rgTagsPanelHtml(st,emptyHint){
  return '<div class="rg2-panel rg2-tags"><div class="rg2-kicker">TAG · 标签 · '
    +rgTagList(st).length+'</div><div class="rg2-tagrow">'+rgTagsHtml(st,emptyHint)+'</div></div>';
}

/* ---------- Voucher 信物（数据驱动 data/rogue_vouchers.json；买了本局永久生效，
   无槽位不可卖。徽章 = 名字 + 悬浮/点按效果气泡；商店在售位走 shop.voucher，
   购买复用 buy 动作，服务端权威价格已含清仓/清算折扣） ---------- */
var RG_VOUCH_ICON='◈';
function rgVoucherList(st){ return (st&&st.vouchers)||[]; }
function rgVoucherAt(i){ return rgVoucherList(RG.st)[i]||null; }
function rgVoucherTipHtml(v){
  return '<b>'+esc(v.name)+'</b><span>'+esc(v.desc||'')+'</span>';
}
function rgVoucherBadgeHtml(v,i){
  return '<button type="button" class="rg2-vbadge" data-rgvouch="'+i+'" aria-label="'+esc(v.name)+'">'
    +'<span class="rg2-vicon" aria-hidden="true">'+RG_VOUCH_ICON+'</span>'
    +'<b>'+esc(v.name)+'</b></button>';
}
function rgVouchersPanelHtml(st,emptyHint){
  var vs=rgVoucherList(st);
  var row=vs.length?vs.map(function(v,i){ return rgVoucherBadgeHtml(v,i); }).join('')
    :(emptyHint?'<span class="rg2-tagempty">'+esc(emptyHint)+'</span>':'');
  return '<div class="rg2-panel rg2-vouchpanel"><div class="rg2-kicker">VOUCHER · 信物 · '+vs.length
    +'</div><div class="rg2-tagrow">'+row+'</div></div>';
}

/* 小丑槽条（blind 与 shop 共用；shop 阶段带卖按钮，悬浮/点击出效果提示 P6.6） */
function rgJrowHtml(st){
  /* 用户实报修复（P7-3）：击破动画期间 RG.st 已是 phase='shop'、画面却冻结在
     盲注帧——「卖」按钮不能只看 phase，必须确认当前显示的就是商店画面。
     P7-4：槽位上限 = st.jokerCap（5 + 负片数量）；负片卡带 N 标记且不占槽。
     B8：① Amber Acorn 的面朝下小丑渲染卡背（名字/贴图/卖价全隐藏，移动按钮
     保留——盲猜着挪位本来就是这关的玩法）；② Verdant Leaf 的「卖 1 张小丑
     解除全削」需要在盲注阶段也能卖——当前 Boss 是 leaf 时盲注中也出「卖」钮。 */
  var shopChrome=rgShopChrome(st,RG.anim,RG.played,RG.cashing);
  /* Verdant Leaf 的「卖 1 张解除全削」：词条被静音键关掉后就不该再提示卖牌了
     （2026-11-18：词条判定统一走 rgBossEff，同服务端 _boss_fx 的 muted 口径）。 */
  var leafEff=rgBossEff(st);
  var blindSell=st.phase==='blind'&&leafEff&&leafEff.effect==='leaf'&&!RG.useMode;
  var canSell=shopChrome||blindSell;
  var cap=Math.max(1,Number(st.jokerCap)||5);
  var jrow='';
  for(var i=0;i<cap;i++){
    var j=st.jokers[i];
    if(j&&j.fd){
      jrow+='<div class="rg2-jslot rg-jslot" data-rjslot="'+i+'">'
        +'<button type="button" class="rg-joker rg2-joker rg2-jback" data-rgj="'+esc(j.uid)
        +'" aria-label="面朝下的小丑"><span class="rg2-jbackface" aria-hidden="true">?</span></button>'
        +'<span class="rg2-jmove"><button type="button" class="rg2-jm" data-rgmove="'+i+'" data-rgdir="-1"'
        +(i===0||RG.pending?' disabled':'')+' aria-label="左移">◀</button>'
        +'<button type="button" class="rg2-jm" data-rgmove="'+i+'" data-rgdir="1"'
        +(i>=st.jokers.length-1||RG.pending?' disabled':'')+' aria-label="右移">▶</button></span>'
        +'</div>';
      continue;
    }
    if(j){
      var ed=j.ed||'';
      var stks=(j.stk)||[];
      var perished=stks.indexOf('perishable')>=0&&!(Number(j.pr)||0);
      var rar=rgRarity(j), live=rgJokerLive(j), counter=rgJokerCounter(j,st), tgt=rgJokerTarget(j,st);
      jrow+='<div class="rg2-jslot rg-jslot '+rgRarityCls(j)
        +(ed?(' rg2-jslot-'+esc(ed)):'')+(perished?' rg2-jdead':'')+'" data-rjslot="'+i+'">'
        +'<button type="button" class="rg-joker rg2-joker'+(ed?(' rg2-ed-'+esc(ed)):'')
        +'" data-rgj="'+esc(j.uid)+'" aria-label="'+esc(j.name
          +(stks.length?(' · '+stks.map(function(s){ return RG_STK_TXT[s]||s; }).join('/')):'')
          +(tgt?(' · '+tgt.line):''))+'">'
        +'<img src="'+rgSticker(j)+'" alt="" width="44" height="44">'
        +'<span class="rg2-jrar" aria-hidden="true">'+RG_RARITY[rar].cn.charAt(0)+'</span>'
        +(ed?('<span class="rg2-jed rg2-jed-'+esc(ed)+'">'+esc(RG_ED_TXT[ed]||ed)+'</span>'):'')
        +(stks.length?('<span class="rg2-jstk'+(perished?' off':'')+'" aria-hidden="true">'
          +stks.map(function(s){
            if(s==='perishable') return perished?'逝':('逝'+j.pr);
            return (RG_STK_TXT[s]||s).charAt(0);
          }).join('')+'</span>'):'')
        +(live?('<span class="rg2-jlive" title="当前累计贡献">'+esc(live.txt)+live.unit+'</span>'):'')
        +(tgt?('<span class="rg2-jtgt" title="'+esc(tgt.line)+'">'+esc(tgt.badge)+'</span>'):'')
        +'<span class="rg2-jname">'+esc(j.name)+'</span></button>'
        +(canSell?'<button type="button" class="rg2-jsell" data-rgact="sell" data-rgsell="'
          +esc(j.uid)+'" data-rgarg="'+esc(j.uid)+'"'+(RG.pending?' disabled':'')
          +(blindSell?' title="卖掉任意 1 张小丑即可解除 Verdant Leaf 的全牌削弱"':'')
          +'>卖 $'+(j.sellV||1)+'</button>':'')
        +'<span class="rg2-jmove"><button type="button" class="rg2-jm" data-rgmove="'+i+'" data-rgdir="-1"'
          +(i===0||RG.pending?' disabled':'')+' aria-label="左移">◀</button>'
        +'<button type="button" class="rg2-jm" data-rgmove="'+i+'" data-rgdir="1"'
          +(i>=st.jokers.length-1||RG.pending?' disabled':'')+' aria-label="右移">▶</button></span>'
        +'<span class="rg2-jdesc"><b>'+esc(j.name)+'</b>'
        +'<em class="rg2-jmeta '+rgRarityCls(j)+'">'+RG_RARITY[rar].en+' · '+RG_RARITY[rar].cn+'</em>'
        +(ed?('<i class="rg2-jedd">'+esc(rgEDefName('editions',ed))+' · '+(ed==='negative'?'不占槽':'计分加成')+'</i>'):'')
        +esc(j.desc||'')
        +(tgt?('<i class="rg2-jtgtline">'+esc(tgt.line)+'</i>'):'')
        +(counter?('<i class="rg2-jcount">'+counter+'</i>'):'')+'</span>'
        +'</div>';
    } else jrow+='<div class="rg2-jslot"><span class="rg2-jph" aria-hidden="true"></span></div>';
  }
  return jrow;
}

function rgOrderButton(st){
  if(st.jokers.length<2) return '';
  return '<button type="button" class="btn rg2-order-open" data-rgact="jorder" aria-haspopup="dialog"'
    +((RG.pending||RG.anim||RG.cashing||RG.useMode)?' disabled':'')+'>调整顺序</button>';
}

function rgOpenJokerOrder(trigger){
  trigger.focus({preventScroll:true});
  RG.bubble=null;
  rgTipHide();
  var original=RG.st.jokers.map(function(j){ return j.uid; });
  var editor=document.createElement('div');
  editor.className='rg2-order';
  editor.innerHTML='<div class="rg2-order-status" role="status"></div>'
    +'<div class="rg2-order-grid" role="group" aria-label="小丑牌触发顺序">'
    +RG.st.jokers.map(function(j){
      var name=j.fd?'面朝下的小丑':j.name;
      var edition=!j.fd&&j.ed?RG_ED_TXT[j.ed]:'';
      return '<button type="button" class="rg2-order-card" data-uid="'+j.uid+'" aria-pressed="false">'
        +'<span class="rg2-order-meta"><span class="rg2-order-pos"></span>'
        +(edition?'<span class="rg2-order-ed">'+esc(edition)+'</span>':'')+'</span>'
        +(j.fd?'<span class="rg2-order-back" aria-hidden="true">?</span>'
          :'<img src="'+rgSticker(j)+'" alt="" width="32" height="32" loading="lazy">')
        +'<span class="rg2-order-name">'+esc(name)+'</span></button>';
    }).join('')+'</div>';
  var status=editor.firstElementChild, grid=editor.lastElementChild, selected=null;
  var idleHint='先点要移动的牌，再点目标位置';
  function updatePositions(){
    Array.from(grid.children).forEach(function(card,i){
      card.querySelector('.rg2-order-pos').textContent=i+1;
    });
  }
  updatePositions();
  status.textContent=idleHint;
  grid.addEventListener('click',function(e){
    var target=e.target.closest('.rg2-order-card');
    if(!target) return;
    if(!selected){
      selected=target;
      selected.setAttribute('aria-pressed','true');
      status.textContent='已选第 '+target.querySelector('.rg2-order-pos').textContent+' 张，点目标位置';
      return;
    }
    var destination=target.querySelector('.rg2-order-pos').textContent;
    if(selected!==target){
      var movingRight=Number(selected.querySelector('.rg2-order-pos').textContent)<Number(destination);
      grid.insertBefore(selected,movingRight?target.nextElementSibling:target);
      updatePositions();
      selected.focus({preventScroll:true});
      status.textContent='已移到第 '+destination+' 位，可继续调整';
    } else {
      status.textContent=idleHint;
    }
    selected.setAttribute('aria-pressed','false');
    selected=null;
  });
  var saved=null, uncertain=false;
  confirmAction({
    title:'调整小丑牌顺序', body:'按编号从小到大触发。排好后一次保存',
    content:editor, okText:'保存顺序', cancelText:'取消', busyText:'保存中…',
    onConfirm:function(){
      var order=Array.from(grid.children,function(card){ return Number(card.dataset.uid); });
      if(!uncertain&&order.every(function(uid,i){ return uid===original[i]; })) return;
      RG.pending=true;
      return new Promise(function(resolve,reject){
        rgPost('reorder',{token:RG.token,Order:order},function(err,d){
          RG.pending=false;
          if(err){
            if(!d) uncertain=true;
            reject(d?err:'保存结果待确认，点「保存顺序」重试');
            return;
          }
          saved=d;
          resolve(true);
        });
      });
    }
  }).then(function(){
    if(!saved){
      if(uncertain) rgMsg('排序结果待确认，重新进入牌局可同步顺序',true);
      return;
    }
    RG.st=saved.state;
    RG.shop=saved.shop;
    if(S.view!=='rogue') return;
    var scrollLeft=$('rgJrow').scrollLeft;
    rgPaint();
    $('rgJrow').scrollLeft=scrollLeft;
    document.querySelector('[data-rgact="jorder"]').focus({preventScroll:true});
    rgMsg('已保存小丑牌顺序');
  });
}

/* P7-3 消耗品槽 ×2（小丑槽下方；图标 + 名，点开详情/使用）。
   effect/param 由 state 下发（机器读集），目标类塔罗/隐生走「选牌模式」，
   其余（星球/钱类/黑洞）点使用即结算；献祭/印记仅盲注阶段可用。 */
var RG_TARGET_FX = ['suit_convert','rank_up','destroy_cards','apply_enh','apply_seal','copy_card','apply_edition'];
var RG_BLIND_FX = ['destroy_random','suit_random','random_enhanced','rank_random'];
var RG_KIND_CN = {planet:'星球卡',tarot:'塔罗牌',spectral:'幻灵卡',joker:'小丑',card:'扑克牌'};
var RG_KIND_SUB = {planet:'星球 ｜ 升级牌型',tarot:'塔罗 ｜ 一次性',spectral:'幻灵 ｜ 高风险高回报'};
var RG_PACK_CN = {tarot:'奥术包',planet:'天界包',spectral:'幻灵包',joker:'小丑包',card:'标准包'};
function rgKindCn(kind){ return RG_KIND_CN[kind]||'消耗品'; }
function rgKindNoun(kind){ return kind==='planet'?'星球':(kind==='spectral'?'幻灵'
  :(kind==='joker'?'小丑':(kind==='card'?'扑克牌':'塔罗'))); }
function rgPackName(kind){ return RG_PACK_CN[kind]||'补充包'; }
function rgPackItemMax(p){ /* 选包弹层的最多可选张数：按内容 kind 对应槽位余量夹紧 */
  var ch=Number(p&&p.choose)||1, st=RG.st||{};
  var kind=(p&&p.kind)||((p&&p.items&&p.items[0]&&p.items[0].kind)||'');
  if(kind==='joker') return Math.max(0,Math.min(ch,(Number(st.jokerCap)||5)-(st.jokers||[]).length));
  if(kind==='card') return ch;
  return Math.max(0,Math.min(ch,(Number(st.consCap)||2)-(st.consumables||[]).length));
}
function rgConsList(st){ return (st&&st.consumables)||[]; }
function rgConsIcon(c){ return (c&&c.icon)||(c&&c.kind==='planet'?'✦':(c&&c.kind==='spectral'?'✶':'✧')); }
function rgConsByUid(uid){
  var arr=rgConsList(RG.st);
  for(var i=0;i<arr.length;i++) if(String(arr[i].uid)===String(uid)) return arr[i];
  return null;
}
/* 2026-11-15 按 Balatro 原版修正愚者：只复制上一张塔罗/星球卡到消耗品槽，
   不立即执行效果、不能复制幻灵；因此它本身不是「目标类」消耗品。 */
function rgConsIsTarget(c){ return !!(c&&RG_TARGET_FX.indexOf(c.effect)>=0); }
/* 2026-11-15 用户反馈「用星球升了级，局内看不到等级」：星球卡详情补一行
   「当前 对子 L1（10×2） → L2（25×3）」——等级号读服务端 handLevelNums，
   数值读本局 handLevels 现值 + 卡面步长。纯展示，不参与算分。 */
function rgPlanetLvLine(c){
  if(!c||c.effect!=='hand_level') return '';
  var p=c.param||{}, t=p.handType;
  if(!t||!TYPE_CN[t]) return '';
  var st=RG.st;
  var cur=(st&&st.handLevels&&st.handLevels[t])||
          {chips:MOCK_BASE[t][0],mult:MOCK_BASE[t][1]};
  var n=rgLevelOf(st,t);
  var ac=Number(p.chips), am=Number(p.mult);
  if(!isFinite(ac)) ac=10;
  if(!isFinite(am)) am=1;
  return '<div class="rg2-conslv"><span>当前 '+TYPE_CN[t]+' L'+n
    +'（'+cur.chips+'×'+cur.mult+'）</span><i aria-hidden="true">→</i>'
    +'<b>L'+(n+1)+'（'+(Number(cur.chips)+ac)+'×'+(Number(cur.mult)+am)+'）</b></div>';
}
function rgConsRowHtml(st,compact){
  var arr=rgConsList(st);
  /* 2026-11-17 用户实报：水晶球把 consCap 加到 3 后，手里 3 张消耗品只显示
     2 张 —— 原来这里写死 for(i<2)，第三张还在 state 里但前端不画。按服务端
     consCap 画（缺省 2），并用 arr.length 兜底，绝不吞掉已持有的卡。 */
  var cap=Math.max(Number(st.consCap)||2, arr.length), html='';
  for(var i=0;i<cap;i++){
    var c=arr[i];
    if(c){
      html+='<div class="rg2-cslot"><button type="button" class="rg2-cbtn '
        +rgConsCls(c)+'" data-rgc="'+esc(c.uid)+'"'
        +(RG.pending?' disabled':'')+' aria-label="'+esc(c.name)+'">'
        +'<span class="rg2-cicon" aria-hidden="true">'+esc(rgConsIcon(c))+'</span>'
        +'<b>'+esc(c.name)+'</b></button></div>';
    } else {
      html+='<div class="rg2-cslot"><span class="rg2-cph"'+(compact?' data-mini="1"':'')
        +' aria-hidden="true">'+(compact?'':'消耗品')+'</span></div>';
    }
  }
  return '<div class="rg2-crow" aria-label="消耗品槽">'+html+'</div>';
}
function rgPaintCons(){
  var host=$('rgModalHost'); if(!host) return;
  var c=rgConsByUid(RG.consUid);
  if(!c){ host.innerHTML=''; RG.modal=null; return; }
  var target=rgConsIsTarget(c);
  var blindOnly=RG_BLIND_FX.indexOf(c.effect)>=0;
  var max=(c.param&&c.param.max)||3;
  var sv=Number(c.sellV)||1;
  var block=RG.pending||RG.anim||!RG.st;
  var inBlind=RG.st&&RG.st.phase==='blind';
  var cannot=(target||blindOnly)&&!inBlind;
  var last=RG.st&&RG.st.lastConsumable;
  var hint;
  if(c.effect==='copy_last'){
    hint=last?('复制上一张「'+last.name+'」到消耗品槽（不立即生效）')
             :'先使用一张塔罗或星球牌，愚者才有东西可复制';
  } else {
    hint=target
      ?(inBlind?('使用后进入选牌模式：选 1–'+max+' 张手牌'):'目标类消耗品只能在盲注阶段使用')
      :(blindOnly
        ?(inBlind?'点「使用」立即结算（随机目标由本局 seed 定）':'这张幻灵只能在盲注阶段使用')
        :(c.effect==='hand_level'
          ?'点「使用」立即升级本局牌型等级（开新局回到 L1）'
          :(c.effect==='create_joker'
            ?'点「使用」立即造一张小丑（稀有度与空槽由服务端校验）'
            :((c.effect==='joker_negative'||c.effect==='joker_edition_wipe'
               ||c.effect==='copy_joker_wipe')
              ?'点「使用」立即作用于随机小丑（结果由服务端 seed 判定）'
              :'随时可用（星球/黑洞立即升级 / 钱类立即到账）'))));
  }
  host.innerHTML=rgModalShell(rgKindCn(c.kind)+' · '+c.name,
    '<div class="rg2-consdetail '+rgConsCls(c)+'">'
    +'<div class="rg2-cicon big" aria-hidden="true">'+esc(rgConsIcon(c))+'</div>'
    +'<b>'+esc(c.name)+'</b><p>'+esc(c.desc||'')+'</p>'
    +rgPlanetLvLine(c)
    +'<div class="rg2-consmeta">'+esc(RG_KIND_SUB[c.kind]||'消耗品 ｜ 一次性')
    +' · 卖价 $'+sv+'</div>'
    +'<div class="rg2-tagactive rg2-conshint">'+esc(hint)+'</div>'
    +'<div class="rg2-consactions">'
    +'<button type="button" class="btn danger rg2-sellbtn" data-rgact="sellcons"'
    +' data-rgarg="'+esc(c.uid)+'"'+(block?' disabled':'')+'>卖 $'+sv+'</button>'
    +'<button type="button" class="btn primary rg2-usebtn" data-rgact="usecons"'
    +' data-rgarg="'+esc(c.uid)+'"'+((block||cannot)?' disabled':'')+'>'
    +(cannot?'当前阶段不可用':(target?'选牌使用 →':'使用'))+'</button>'
    +'</div>'
    +'</div>');
}

/* 竖屏按实际视口设置牌桌最小高度，内容超高时由 CSS 自然撑开
   桌面沿用锁高方案，横屏沿用独立的紧凑布局 */
/* 小丑槽条「溢出才横滚」（2026-11-17 用户实报：PC 上一排 13 张面朝下小丑冲出牌桌、
   压到左轨上还滚不动）。槽条一格一卡 flex:0 0 auto 不换行，桌面主区装不下 10 张
   以上时，overflow:visible 会让卡片越过面板边界；窄屏已由 CSS 一律横滚兜底，这里补
   「宽屏但真的溢出」的情况：量最左/最右子项的实际占位（offsetLeft/offsetWidth，绝对
   定位的说明气泡不参与），超出容器才挂 .rg2-jscroll。**只有溢出才变滚动容器**，
   没溢出时保持 overflow:visible —— PC 悬浮说明气泡靠溢出显示，不能被裁。 */
function rgFitJrow(){
  var row=document.getElementById('rgJrow'); if(!row) return;
  /* 商店 OWNED 那条同一个 id：它是 wrap 换行布局（`.rg2-owned .rg2-jrow`），
     不能变滚动容器（会裁掉悬在卡外的小丑「卖」按钮和气泡）。 */
  if(row.closest&&row.closest('.rg2-owned')){ row.classList.remove('rg2-jscroll'); return; }
  var minL=0,maxR=0,first=true;
  for(var i=0;i<row.children.length;i++){
    var el=row.children[i], l=el.offsetLeft, r=l+el.offsetWidth;
    if(first){ minL=l; maxR=r; first=false; }
    else { if(l<minL) minL=l; if(r>maxR) maxR=r; }
  }
  row.classList.toggle('rg2-jscroll', (maxR-minL)>(row.clientWidth||0)+1);
}
function rgFitAvail(){
  var mm=(window.matchMedia&&window.matchMedia.bind(window))||null;
  var w=document.querySelector('#rgHost .rg2-wrap'); if(!w) return;
  var portrait=mm&&mm('(max-width:759px) and (orientation:portrait)').matches;
  var rail=w.querySelector('.rg2-rail'), core=w.querySelector('.rg2-rail-core');
  var more=w.querySelector('#rgRailMore'), score=w.querySelector('.rg2-scorebox');
  var calc=w.querySelector('#rgCount');
  var blindTools=w.querySelector('.rg2-blind-tools');
  var sort=w.querySelector('[data-rgact="sort"]');
  var scoreHome=portrait?w.querySelector('.rg2-score-slot'):core;
  var calcHome=portrait?w.querySelector('.rg2-calc-slot'):core;
  var moreHome=portrait?w.querySelector('.rg2-detail-slot'):rail;
  if(calcHome!==calc.parentNode){
    scoreHome.appendChild(score);
    calcHome.appendChild(calc);
    moreHome.appendChild(more);
    if(blindTools) (portrait?w.querySelector('.rg2-detail-slot'):w.querySelector('.rg2-blind-tool-slot')).prepend(blindTools);
    if(sort){
      var sortHome=w.querySelector(portrait?'.rg2-hand-tools':'.rg2-actions');
      sortHome.insertBefore(sort,sortHome.lastElementChild);
    }
  }
  rgFitJrow();                    /* 槽条溢出才横滚（paint / resize 都会经过这里） */
  if(portrait){
    var top=w.getBoundingClientRect().top+window.scrollY;   /* 文档坐标：不随页面滚动变 */
    var avail=Math.max(320, Math.round(window.innerHeight-top-8));
    w.style.setProperty('--rg2-avail', avail+'px');
    return;
  }
  if(!(mm && mm('(min-width:760px) and (min-height:740px)').matches)){
    w.style.removeProperty('--rg2-avail');
    return;
  }
  /* 桌面：扣掉外层 .rg2-tbl 的下 padding + 边框，牌桌底才真正落在视口底以内。
     2026-11-17 用户实机反馈补丁：不要无条件锁视口高 —— 桌面列高由左轨内容决定，
     视口比内容高时硬锁会把 1fr 舞台和左轨底部一起撑出大片空白（「PC 窗口又被
     拉长了」）。先把高度设 auto 量一次自然高度：装得下就保持内容高度（手牌与
     出牌按钮仍会被舞台推到左轨底部、跟左轨对齐），只有自然高度真的超过视口才
     锁到视口（把出牌按钮收回首屏）。 */
  var tbl=w.closest?w.closest('.rg2-tbl'):null;
  var cs=tbl?getComputedStyle(tbl):null;
  var pad=cs?(parseFloat(cs.paddingBottom)||0):0;
  var bor=cs?(parseFloat(cs.borderBottomWidth)||0):0;
  var dtop=w.getBoundingClientRect().top+window.scrollY;
  var davail=Math.max(360, Math.round(window.innerHeight-dtop-pad-bor-2));
  w.style.setProperty('--rg2-avail', 'auto');
  var natural=Math.round(w.getBoundingClientRect().height);
  if(natural>davail){
    w.style.setProperty('--rg2-avail', davail+'px');
    /* 锁高后行动作行仍被裁（桌面主区跟 wrap 1:1 长，抬高 wrap 只会让按钮一起往下
       走，抬不动）：解回内容高度、让页面滚 —— 宁可多滚一屏，不能把「确认使用」
       这类主操作裁在 overflow:hidden 里（DESIGN §0.1）。选牌态多一条 usebar
       最容易撞到这条（2026-11-17 用户实报竖屏同款问题的桌面版）。 */
    var act=w.querySelector('.rg2-actions');
    if(act&&act.getBoundingClientRect().bottom>w.getBoundingClientRect().bottom+2){
      w.style.setProperty('--rg2-avail', 'auto');
    }
  }
}

/* ---------- 竖屏手牌宽度：按容器实宽缩牌，8 张不用横滚（2026-11-17 视觉审查 P0-3 附带） ----------
   手牌是 flex 扇形排布，牌宽写死 44px 时 8 张要 304px，加内边距 24px 共 328px，
   而 360/390 宽的手机容器只给 282/312px → 最后一张被切掉，只能横滚才看得全。
   这里渲染后量一次真实内容宽（用 offsetWidth/offsetLeft 量，不受扇形 rotate 影响），
   放不下就按比例缩 --rg2-cardw/--rg2-cardh；卡间距（margin）不缩，所以迭代三轮收敛。
   只在竖屏手机生效：桌面/横屏把内联值清掉，布局零变化。 */
function rgFitHand(){
  var tbl=document.querySelector('#rgHost .rg2-tbl'); if(!tbl) return;
  if(!(window.matchMedia&&window.matchMedia('(max-width:759px) and (orientation:portrait)').matches)){
    tbl.style.removeProperty('--rg2-cardw');
    tbl.style.removeProperty('--rg2-cardh');
    return;
  }
  var hand=document.querySelector('#rgHost #rgHand'); if(!hand) return;
  /* 先回基准值再量：否则上一轮缩过的牌宽会污染这次的测量结果 */
  tbl.style.removeProperty('--rg2-cardw');
  tbl.style.removeProperty('--rg2-cardh');
  var slots=hand.querySelectorAll('.rg2-slot'), n=slots.length; if(!n) return;
  var cs=getComputedStyle(hand);
  var avail=hand.clientWidth-parseFloat(cs.paddingLeft)-parseFloat(cs.paddingRight);
  if(!(avail>0)) return;
  for(var i=0;i<3;i++){
    var first=slots[0], last=slots[n-1];
    var W=(last.offsetLeft+last.offsetWidth)-first.offsetLeft;
    if(!(W>0)||W<=avail+0.5) break;
    var cur=parseFloat(getComputedStyle(tbl).getPropertyValue('--rg2-cardw'))||44;
    var curh=parseFloat(getComputedStyle(tbl).getPropertyValue('--rg2-cardh'))||62;
    var nw=Math.max(44, Math.floor(cur*(avail/W)*10)/10);
    var nh=Math.max(48, Math.floor(curh*(avail/W)*10)/10);
    if(nw>=cur) break;
    tbl.style.setProperty('--rg2-cardw', nw+'px');
    tbl.style.setProperty('--rg2-cardh', nh+'px');
  }
}

function rgPaint(){
  var h=$('rgHost'); if(!h||!RG.st) return;
  var st=RG.st;
  if(RG.hold) st=Object.assign({},RG.st,RG.hold);
  /* 终局屏只在没有出牌动画时接管：最后一手没达标时 d.state.phase 已是 over，
     若在这里直接画 GAME OVER，会把本手算分/结算动画整段吞掉（2026-11-15 用户实报）。 */
  if(st.phase==='over'&&!RG.anim&&!RG.played){ rgPaintOver(); return; }
  if(st.phase==='shop' && !RG.played){
    if(RG.shop){ rgPaintShop(); return; }
    rgOpenShop(); return;
  }
  /* 发牌动画只在「新一手牌」触发：选牌/排序/动画中的重绘不重放 */
  var key=rg2DealKey(st), dealing=false;
  if(!RG.hold&&!RG.anim){
    dealing=(key!==RG.lastDealKey);
    RG.lastDealKey=key;
  }
  /* v4 §9 多阶段 Boss：分段进度条 + 阶段角标 + 战前「放弃阶段」二选一。
     纯展示层：分数/过段/结算全部信服务端（bossPhaseLeft 是当前段剩余的
     权威值；roundScore 在分段下会因溢出提前越过 blindReq，不作过段判据）。 */
  if(RG.bossTouchDepth!==st.depth){ RG.bossTouchDepth=st.depth; RG.bossTouched=false; }
  var boss=st.blindNo===2;
  var mphN=Number(st.bossPhases)||0;
  var mph=!!(boss&&mphN>=2&&!st.bossPhaseSkipped);
  var mphPh=Math.max(1,Number(st.bossPhase)||1);
  var pct=rgBarPct(st);
  var gap=mph?Math.max(0,Number(st.bossPhaseLeft)||0)
    :Math.max(0,st.blindReq-st.roundScore);
  var danger=gap>0&&st.hands<=1;
  var bfx=(boss&&st.boss&&st.boss.effect)?st.boss:null;   /* P7-2 Boss 词条 */
  var blk=rg2Blocked();                                   /* P7-2 入口拒绝 */
  var actionNote=RG.useMode?RG.useMode.error:blk;
  var pv=rg2Pv();
  var previousRail=$('rgRailMore');
  var railFold=!previousRail||previousRail.classList.contains('folded');
  var jrow=rgJrowHtml(st);
  var played='';
  if(RG.played&&RG.played.length){
    RG.played.forEach(function(c,pi){
      played+=rgCardHtml(c,'pcard rg-pcard','data-rp="'+pi+'" tabindex="-1" disabled');
    });
  } else if(RG.useMode){
    played='<span class="rg2-preview rg2-usepv">'+esc(RG.useMode.name)+' · 选 '
      +RG.sel.length+' / '+RG.useMode.max+' 张手牌作目标</span>';
  } else if(pv) played=rgPvChipHtml();
  else played='<span class="rg2-preview dim">点选手牌凑牌型 · 每手 1～5 张</span>';
  var lock=(RG.pending||RG.anim)?' disabled':'';
  var actions;
  if(RG.useMode){
    actions='<button type="button" class="rg2-btn play" data-rgact="useconfirm"'
      +((RG.sel.length&&!lock)?'':' disabled')+'>确认使用<kbd>↵</kbd></button>'
      +'<button type="button" class="rg2-btn sort" data-rgact="usecancel"'+lock+'>取消</button>'
      +'<button type="button" class="rg2-btn discard" disabled>出牌/弃牌暂停</button>';
  } else {
    actions='<button type="button" class="rg2-btn play" data-rgact="play"'
      +((RG.sel.length&&st.hands>0&&!lock&&!blk)?'':' disabled')
      +(blk?(' title="'+esc(blk)+'"'):'')+'>出牌<kbd>↵</kbd></button>'
      +'<button type="button" class="rg2-btn sort" data-rgact="sort"'+lock+'>理牌 · '
      +(RG.sort==='rank'?'点数':'花色')+'</button>'
      +'<button type="button" class="rg2-btn discard" data-rgact="discard"'
      +((RG.sel.length&&st.discards>0&&!lock)?'':' disabled')+'>弃牌<kbd>D</kbd></button>';
  }
  /* 选中集存原始手牌下标；RG.hold 是出牌动画的旧手牌快照，动画期间不显示选中态。
     B8：Cerulean Bell 的强制牌渲染时自动并入选中集（点击在事件层禁止取消）。 */
  var bellIdx=(!RG.hold&&!RG.useMode)?rgBellIdx(st):-1;
  if(bellIdx>=0&&RG.sel.indexOf(bellIdx)<0) RG.sel.push(bellIdx);
  var entries=RG.hold
    ? RG.hold.hand.map(function(c,i){ return {c:c,i:i}; })
    : rgHandEntries();
  var n=entries.length;
  var cards=entries.map(function(e,i){
    var c=e.c, k=e.i, sel=!RG.hold&&(RG.sel.indexOf(k)>=0||k===bellIdx);
    return '<span class="rg2-slot'+(dealing?' rg2-deal':'')+'" style="'+rg2Fan(i,n)+'">'
      +rgCardHtml(c,'rg-card'+(sel?' sel':''),
        'data-rgk="'+k+'" aria-pressed="'+sel+'"'
        +(c&&c.fd?'':' data-tip="'+esc(rgCardTip(c))+'"'))
      +'</span>';
  }).join('');
  var reward='<div class="rg2-reward"><span>基础过关奖励</span><b>$'+st.BlindReward+'</b></div>';
  var bossPreview=!boss&&st.bossNext?'<div class="rg2-bossnext" role="note">'
    +'<span class="rg2-bossname">本章 Boss · '+(st.bossNext.showdown?'终局 · ':'')
    +esc(st.bossNext.name)+'</span><span class="rg2-bossdesc">'
    +esc(st.bossNext.desc||'')+'</span></div>':'';
  var badges=rgDeckBadge(st.deck)+rgStakeBadge(st.stake)+rgChallengeBadge(st.challenge)
    +rgCCBadge(st.cc)+rgItemBadge(st.item);
  /* 2026-11-17：RULE/TAG/VOUCHER 三块在 PC 移到出牌区顶部（左轨只留仪表），
     手机竖屏/横屏仍留在左轨折叠区。两处用同一段 HTML，靠 CSS 二选一显示；
     面板本身没有 id，tag/voucher 按钮靠 data 属性 + 索引委托，重复副本安全。 */
  var infoPanels=rgRulePanelHtml(st)
    +rgTagsPanelHtml(st,'跳过小盲/大盲可以换标签')
    +rgVouchersPanelHtml(st,'商店里买「信物」，本局永久生效');
  h.innerHTML='<div class="tbl rg-tbl rg2-tbl" id="rgTable"><div class="rg2-wrap">'
    /* ── 左轨：核心三块（盲注/分数/预览）常驻，其余仪表在手机竖屏收进折叠区。
          桌面与横屏保持原来的一屏全览；折叠只在窄竖屏生效（2026-11-16）。 ── */
    +'<aside class="rg2-rail">'
    +'<div class="rg2-rail-core">'
    +'<div class="rg2-panel rg2-blind'+(boss?' boss':'')+(danger?' rg2-danger':'')+'">'
    +'<div class="rg2-kicker">'+(boss?'BOSS BLIND':'BLIND')+' · '+(st.endless?'ENDLESS':'ANTE '+st.ante)+'</div>'
    +'<div class="rg2-blind-name">'+(st.endless?'无尽层 · ':'第'+st.ante+'章 · ')+esc(st.blindName)+'</div>'
    +'<div class="rg2-blind-badges">'+badges+'</div>'
    +((st.challenge&&st.chWon)?'<div class="rg2-chwon" role="status">✓ 挑战目标已达成</div>':'')
    +(bfx?(function(){ var bk=rgBossKind(bfx);
      return '<div class="rg2-bossfx'+(st.boss.muted?' muted':'')+'" role="note"><i class="rg2-bosskind" aria-hidden="true">'
        +bk.icon+' '+bk.cn+'</i><span class="rg2-bossname">'+esc(bfx.name)
        +(mph?(' <span class="rg2-phasebadge" role="status">阶段 '+mphPh+'/'+mphN+'</span>'):'')
        +'</span><span class="rg2-bossdesc">'+esc(bfx.desc||'')
        +(mph?' · 共 '+mphN+' 段，每手最多打掉一段（溢出不结转）':'')
        +(st.boss.muted?'（本关已用静音键失效）':'')+'</span></div>'; })():'')
    +(bossPreview?'<div class="rg2-blind-preview">'+bossPreview+'</div>':'')
    +(!RG.useMode&&st.bossReroll&&st.bossReroll.can?('<div class="rg2-skiprow"><button type="button"'
      +' class="rg2-skipbtn" data-rgact="reroll_boss"'+lock+'>换个 Boss（$'+st.bossReroll.cost
      +' · 剩 '+st.bossReroll.left+' 次）</button></div>'):'')
    /* v4 §9.3 战前二选一：放弃阶段=按普通 Boss 打（不拿多阶段迎战奖励）。
       只在未出牌/未弃牌时显示（本关出过牌服务端也 400 拒收）；出牌后隐藏。 */
    +(mph&&st.phase==='blind'&&!RG.useMode&&!RG.bossTouched
      ?('<div class="rg2-skiprow"><button type="button" class="rg2-skipbtn" data-rgact="bossphase"'+lock
        +'>放弃阶段（按普通 Boss 打）</button></div>'):'')
    +'<div class="rg2-targetline"><div class="rg2-score-slot"></div>'
    +'<div class="rg2-req"><small>'+(mph?('共 '+mphN+' 段 · 本段还差 '+gap):('至少得分'+(gap>0?(' · 还差 '+gap):' · 已达标')))+'</small><b>'+st.blindReq+'</b></div></div>'
    +reward
    +'<div class="rg2-progress rg-bar'+(mph?' rg2-phasebar':'')+'" id="rgBar"><i style="width:'+pct+'%"></i>'
    +(mph?rgPhaseBarHtml(st):'')+'</div>'
    +'<div class="rg2-need"><span>剩 <b>'+st.hands+'</b> 手</span>'
    +'<span class="rg2-discards-left">可弃 <b>'+st.discards+'</b> 次</span>'
    +'<span class="rg2-needstate'+(gap>0?'':' ok')+'">'+(gap>0?'未达标':'已达标')+'</span></div>'
    +'<div class="rg2-blind-tool-slot">'
    +(st.phase==='blind'&&!RG.useMode?('<div class="rg2-blind-tools">'
      +(st.canSkip?('<div class="rg2-skiprow"><button type="button" class="rg2-skipbtn"'
        +' data-rgact="skip"'+lock+'>跳过 · 换标签</button></div>'):'')
      +'<div class="rg2-quitrow"><button type="button" class="rg2-link danger"'
      +' data-rgact="concede"'+lock+'>认输并结算</button></div></div>'):'')+'</div>'
    +(st.noPlay&&!RG.useMode?('<div class="rg2-noplay" role="status">本关已无合法出牌'
      +'（手牌已空 / The Psychic 要求打满 5 张而手牌不足 / 挑战禁用牌型）；'
      +'可以点「认输并结算」。若身上还有改牌类消耗品，先试试它们。</div>'):'')
    +'</div>'
    +'<div class="rg2-panel rg2-scorebox"><small>回合分数 / 第 '+st.depth+' 层</small>'
    +'<b class="rg-score" id="rgScore" data-v="'+st.roundScore+'">'+rgBig(st.roundScore)+'</b></div>'
    +'<div class="rg2-panel rg2-calc rg-countline" id="rgCount">'+rgCalcInner()+'</div>'
    +'</div>'
    +'<div class="rg2-rail-more'+(railFold?' folded':'')+'" id="rgRailMore">'
    +'<button type="button" class="rg2-rail-morehead" data-rgact="railfold"'
    +' aria-controls="rgRailDetails" aria-expanded="'+(railFold?'false':'true')+'">'
    +(bossPreview?'Boss 预告与本局详情':'本局详情')+' <span>'
    +(railFold?'展开 ▾':'收起 ▴')+'</span></button>'
    +'<div class="rg2-rail-morebody" id="rgRailDetails">'
    +'<div class="rg2-mobile-meta">'+badges+bossPreview+reward+'</div>'
    +rgRunConfHtml(st)
    +'<div class="rg2-rail-info">'+infoPanels+'</div>'
    +'<div class="rg2-counters">'
    +'<div class="rg2-counter key'+(st.hands===0?' zero':'')+'"><small>出牌</small><b>'+st.hands+'</b></div>'
    +'<div class="rg2-counter key'+(st.discards===0?' zero':'')+'"><small>弃牌</small><b>'+st.discards+'</b></div>'
    +'<div class="rg2-counter"><small>底注</small><b>'+st.ante+(st.endless?'+':'')+'</b></div>'
    +'<div class="rg2-counter"><small>回合</small><b>'+st.depth+'</b></div></div>'
    +'<div class="rg2-wallet"><small>钱包</small><b class="rg-money" id="rgMoney">$'+st.money+'</b></div>'
    +'<div class="rg2-railtools">'
    +'<button type="button" class="rg2-link" data-rgact="runconf">本局规则</button>'
    +'<button type="button" class="rg2-link" data-rgact="types">牌型一览</button>'
    +'<button type="button" class="rg2-link" data-rgact="dex">收藏图鉴</button></div>'
    +'</div></div>'
    +'</aside>'
    /* ── 中央：小丑 → 舞台 → 扇形手牌 + 牌堆 → 操作 ── */
    +'<section class="rg2-main">'
    +'<div class="rg2-jtop">'
    +(st.jokers.length>1?'<div class="rg2-order-head"><span class="rg2-kicker">小丑 · '
      +st.jokers.length+'</span>'+rgOrderButton(st)+'</div>':'')
    +'<div class="rg2-jrow rg-jrow" id="rgJrow">'+jrow+'</div>'
    +rgConsRowHtml(st)
    +(RG.useMode?('<div class="rg2-usebar" role="status">'+esc(RG.useMode.name)
      +' · 选 1–'+RG.useMode.max+' 张手牌，点「确认使用」结算</div>'):'')
    +'</div>'
    +'<div class="rg2-topinfo">'+infoPanels+'</div>'
    +'<div class="rg2-stage"><span class="rg2-stageinfo">'
    +(RG.useMode?('塔罗目标 '+RG.sel.length+' / '+RG.useMode.max):
      (RG.played&&RG.played.length?'结算中':(RG.sel.length?'已选 '+RG.sel.length+' / 5':'出牌区')))+'</span>'
    +'<div class="rg2-played rg-played" id="rgPlayed">'+played+'</div></div>'
    +'<div class="rg2-calc-slot"></div>'
    +'<div class="rg2-bottom"><div class="rg2-hand" id="rgHand">'+cards+'</div>'
    +'<div class="rg2-hand-tools"><div class="rg2-deck" data-rgact="deckmx" role="button" tabindex="0" aria-label="查看牌组">'
    +'<div class="rg2-deckcard">✦</div><b>'+st.deckLeft+' / '+(Number(st.deckTotal)||52)+'</b><span>查看牌组</span></div></div></div>'
    +'<div class="rg2-actionwrap"><div class="rg2-actions">'+actions+'</div>'
    +'<div class="rg2-actionnote" id="rgActionNote" role="status"'+(actionNote?'':' hidden')+'>'+esc(actionNote||'')+'</div>'
    +'</div><div class="rg2-detail-slot"></div></section></div></div>';
  rgPaintModal();                               /* T5-A：弹层开着时随 RG.st 现值刷新 */
  rgFitHand();                                  /* P0-3：竖屏按实测容器宽缩牌（先缩牌，再量高度） */
  rgFitAvail();                                 /* P0-3：竖屏按实测可用高度锁牌桌 */
}
/* 计分区内部结构（P6.7 #7：nowrap 防手机端换行跳动；选牌时经 rgPaintCalc 原地刷新）。
 * T1 分解式（2026-11-14 用户反馈「选中两对为啥显示 50 不是 20×2」）：筹码盒拆成
 * (基础 + 牌面) 两段、倍率盒照旧、eqtotal 下小字给「基础 N · 牌面 N」明细——
 * 数值口径零改动（chips/mult/总分与 rgPreviewBase 完全一致），只拆展示。 */
function rgBpText(bp){
  return bp==null||bp===10000?'':'× '+(bp/10000);
}
function rgCalcInner(){
  /* 出牌动画期间：计分区定格在「牌型等级」基础值，后续 breakdown 逐事件把
     牌面筹码 / 小丑 / 持有增益加进来（Balatro 口径，选牌阶段绝不剧透最终分）。 */
  var scoring=!!(RG.played&&RG.played.length&&RG.playBase);
  var pv=scoring?RG.playBase:rg2Pv();
  if(pv&&pv.void){
    /* 0 分空过（2026-11-17 用户拍板）：The Eye/Mouth 下打异型/重复牌型不再被拒，
       本手 0 分。这里不给「会算出来的分」，直接 0 + 原因，避免先亮 490 再变 0。 */
    return '<div class="rg2-handtype"><b>'+esc(TYPE_CN[pv.handType]||pv.handType)
      +'</b><i>0 分</i></div>'
      +'<div class="rg2-eq"><b class="rg-chips rg2-chips" id="rgChips" data-v="0">0</b>'
      +'<i>×</i><b class="rg-mult rg2-mult" id="rgMult" data-v="0">0</b></div>'
      +'<div class="rg2-eqtotal"><span class="rg2-fclabel">本手</span>'
      +'<b class="rg2-fcscore">0</b>'
      +'<i id="rgEqNote">'+esc(pv.voidReason||'本手 0 分')+'</i></div>';
  }
  var t=pv?(TYPE_CN[pv.handType]||pv.handType):null;
  var lv=pv?rgLevelOf(RG.st,pv.handType):'';
  var pc=pv?pv.chips:0, pm=pv?pv.mult:0;
  var bpText=pv?rgBpText(pv.bp):'';
  var note=scoring?'结算中 · 逐张加成':(pv?'含确定性小丑 · 概率/随机项不计':'选牌后显示伤害预览');
  var dec=pv&&pv.base!=null;
  /* P7-3：三段式「基础 + 牌面 + 小丑」。预览/结算的 pv 都带 cardOnly/jokerChips
     （结算 playBase 只有 cardChips，第三段 0 起隐藏，joker/held 事件到来再亮）。 */
  var cardVal=dec?((pv.cardOnly!=null)?pv.cardOnly:(pv.cardChips||0)):0;
  var jokerVal=dec?(pv.jokerChips||0):0;
  var jokerShown=!!jokerVal;
  var jokerAbs=Math.abs(jokerVal);
  if(dec) note='基础 '+pv.base+' · 牌面 '+cardVal
    +(jokerShown?(' · 小丑 '+(jokerVal<0?'−':'+')+jokerAbs):'');
  var chipsBox=dec
    ?('<b class="rg-chips rg2-chips" id="rgChips" data-v="'+pc+'" title="筹码合计 '+pc+'">'
      +'<span class="rg2-cbase" id="rgChipsB" data-v="'+pv.base+'">'+pv.base+'</span>'
      +'<i class="rg2-cplus">+</i>'
      +'<span class="rg2-ccards" id="rgChipsC" data-v="'+cardVal+'">'+cardVal+'</span>'
      +'<i class="rg2-cplus rg2-cjplus" id="rgChipsJPlus"'+(jokerShown?'':' style="display:none"')+'>'
      +(jokerVal<0?'−':'+')+'</i>'
      +'<span class="rg2-cjoker" id="rgChipsJ" data-v="'+jokerVal+'"'
      +(jokerShown?'':' style="display:none"')+'>'+jokerAbs+'</span></b>')
    :('<b class="rg-chips rg2-chips" id="rgChips" data-v="'+pc+'">'+pc+'</b>');
  var forecast='';
  if(pv){
    var fscore=Number(pv.score)||0;
    var freq=Number(RG.st&&RG.st.blindReq)||0;
    var fsci=scoring?'':rgSci(fscore);
    forecast='<span class="rg2-fclabel">'+(scoring?'本手得分':'预计本手')+'</span>'
      +'<b class="rg2-fcscore" title="精确值 '+fscore+'">'+rgBig(fscore)+'</b>'
      +(fsci?'<span class="rg2-scitag">≈'+fsci+'</span>':'')
      +'<i id="rgEqNote">'+note+'</i>';
    if(!scoring&&freq>0){
      var fratio=((Number(RG.st.roundScore)||0)+fscore)/freq;
      var fpass=fratio>=1;
      var fpct=Math.max(0,Math.min(100,fratio*100));
      var fmeta=fpass?('预计达目标的 '+rgBig(Number(fratio.toFixed(2)))+' 倍')
        :('预计达标进度 '+Math.floor(fpct)+'%');
      forecast+='<div class="rg2-fcbar'+(fpass?' ok':'')+'" aria-hidden="true">'
        +'<i style="width:'+fpct.toFixed(1)+'%"></i></div>'
        +'<div class="rg2-fcmeta">'+esc(fmeta)+'</div>';
    }
  } else {
    forecast='<i id="rgEqNote">'+note+'</i>';
  }
  return '<div class="rg2-handtype">'+(t?('<b>'+esc(t)+'</b><i>L'+lv+'</i>'):'牌型 · 待选')+'</div>'
    +'<div class="rg2-eq">'+chipsBox
    +'<i>×</i><b class="rg-mult rg2-mult" id="rgMult" data-v="'+pm+'">'+pm+'</b>'
    +'<span class="rg2-bp" id="rgBp"'+(bpText?'':' hidden')+'>'+bpText+'</span></div>'
    +'<div class="rg2-eqtotal'+(scoring?' scoring':'')+'">'+forecast+'</div>';
}
function rgPaintCalc(){
  var c=$('rgCount'); if(c) c.innerHTML=rgCalcInner();
}

/* P6-1 选牌预览：rgPreview（rogue_preview.js 纯函数，§5 冻结序）非权威，仅供出牌前参考。
 * 显示「对子 L1 ｜ 42 × 4 ＝ 168」，近似项（chance 期望 / Misprint 区间）走 notes 小字。 */
function rgSelIdxs(){
  /* 选中 = 原始手牌下标（服务端 cards 接受 int）；预览按升序归一。
     重复牌（隐生复制）各有各的下标，不再靠 r*4+s 的牌面键。 */
  return RG.sel.slice().sort(function(a,b){ return a-b; });
}
function rgPvChipHtml(){
  var blk=rg2Blocked();                       /* P7-2：词条拒绝时 chip 换成拒绝文案 */
  if(blk) return '<span class="rg2-preview rg2-pvblock">'+esc(blk)+'</span>';
  var pv=rg2Pv();
  if(!pv) return '<span class="rg2-preview dim">点选手牌凑牌型 · 每手 1～5 张</span>';
  if(pv.void)                                  /* 0 分空过（The Eye/Mouth 限制） */
    return '<span class="rg2-preview rg2-pvblock">'+esc(pv.voidReason||'本手 0 分')+'</span>';
  var t=TYPE_CN[pv.handType]||pv.handType;
  /* T1 分解式 + P7-3：预览含确定性小丑（rgPreview），三段「基础+牌面+小丑」。 */
  var cardVal=(pv.cardOnly!=null)?pv.cardOnly:(pv.cardChips||0);
  var jokerVal=pv.jokerChips||0;
  var expr=(pv.base!=null?pv.base:pv.chips)+'+'+cardVal
    +(jokerVal?(('+'+(jokerVal<0?'('+jokerVal+')':jokerVal))):'');
  var tail=(pv.notes&&pv.notes.length)
    ?pv.notes.slice(0,2).join(' · ')
    :'含确定性小丑；概率/随机项不计';
  var bpText=rgBpText(pv.bp);
  var txt=esc(t)+' <b>L'+rgLevelOf(RG.st,pv.handType)+'</b> ｜ ('
    +expr+') × '+pv.mult+(bpText?' '+bpText+' → ':' ＝ ')
    +'<b title="精确值 '+pv.score+'">'+rgBig(pv.score)+'</b>'
    +'<span class="rg2-pvbase">'+esc(tail)+'</span>';
  return '<span class="rg2-preview">'+txt+'</span>';
}
function rgPaintShop(){
  var st=RG.st, sh=RG.shop;
  if(!sh){ rgOpenShop(); return; }
  var lock=RG.pending?' disabled':'';
  var free=!!sh.free;                              /* P7-1 优惠券：本店小丑免费 */
  var pending=(sh.pendingPack||[]);                /* P7-3：已买待选的补充包 */
  var cards=sh.jokers.map(function(j,i){
    var cap=Math.max(1,Number(st.jokerCap)||5);
    var neg=(j.ed==='negative');
    var full=neg?false:(st.jokers.length>=cap);
    var cost=free?0:(Number(j.cost)||0), poor=(st.money+(Number(st.debtFloor)||0))<cost, isFree=(free||cost===0);
    var stks=(j.stk)||[];
    return '<div class="rg2-shopcard '+rgRarityCls(j)
      +(j.ed?(' rg2-ed-'+esc(j.ed)):'')+'" data-rgid="'+esc(j.id)+'" style="--rg2-i:'+i+'"><span class="rg2-price">'
      +(isFree?'免费':('$'+cost))+'</span>'
      +rgRarityTag(j)
      +(j.ed?('<span class="rg2-shoped rg2-shoped-'+esc(j.ed)+'">'+esc(RG_ED_TXT[j.ed]||j.ed)+'</span>'):'')
      +(stks.length?('<span class="rg2-shopstk" title="'+esc(stks.map(function(s){ return RG_STK_TXT[s]||s; }).join(' / '))+'">'
        +stks.map(function(s){ return (RG_STK_TXT[s]||s).split(' ')[0]; }).join('/')+'</span>'):'')
      +'<img src="'+rgSticker(j)+'" alt="" width="48" height="48">'
      +'<b>'+esc(j.name)+'</b><span class="rg2-shopdesc" title="'+esc(j.desc)+'">'+esc(j.desc)+'</span>'
      +'<button type="button" class="rg2-buy" data-rgact="buy" data-rgarg="'+esc(j.id)+'"'
      +((poor||full||RG.pending)?' disabled':'')+'>'
      +(poor?('还差 $'+(cost-st.money-(Number(st.debtFloor)||0))):(full?'槽满 · 先卖旧的':(isFree?'免费拿':('买入 · $'+cost))))+'</button>'
      +'</div>';
  }).join('');
  /* P7-3 货架：消耗品 1 张（$3，星球/塔罗随机，槽满禁用）+ 补充包 1 个
     （$4，买后弹 3 选 1；待选时卡片变「继续选包」）。
     Voucher：每家店固定 1 个信物位（服务端派生；买了本局永久生效）。 */
  var fullC=(st.consumables||[]).length>=(Number(st.consCap)||2);
  var consCard='';
  var c0=(sh.consumables||[])[0];
  if(c0){
    var poorC=(st.money+(Number(st.debtFloor)||0))<c0.cost;
    consCard='<div class="rg2-shopcard rg2-cons-shop '+rgConsCls(c0)
      +'" data-rgid="'+esc(c0.id)+'" style="--rg2-i:2"><span class="rg2-price">$'+(Number(c0.cost)||0)+'</span>'
      +'<div class="rg2-cicon big" aria-hidden="true">'+esc(rgConsIcon(c0))+'</div>'
      +'<b>'+esc(c0.name)+'</b><span class="rg2-shopdesc">'+esc(c0.desc)+'</span>'
      +'<button type="button" class="rg2-buy" data-rgact="buy" data-rgarg="'+esc(c0.id)+'"'
      +((poorC||fullC||RG.pending)?' disabled':'')+'>'
      +(poorC?('还差 $'+((Number(c0.cost)||0)-st.money-(Number(st.debtFloor)||0))):(fullC?'槽满 · 先用一张':(c0.kind==='planet'?'买入 · 升级牌型':(c0.kind==='spectral'?'买入 · 一张幻灵':'买入 · 一张塔罗'))))+'</button>'
      +'</div>';
  }
  var vchCard='';
  [sh.voucher, sh.voucher2].forEach(function(v,vi){
    if(!v) return;
    var poorV=(st.money+(Number(st.debtFloor)||0))<(Number(v.cost)||0);
    vchCard+='<div class="rg2-shopcard rg2-vouch-shop" data-rgid="voucher:'+esc(v.id)+'" style="--rg2-i:'+(4+vi)+'">'
      +'<span class="rg2-price">$'+(Number(v.cost)||0)+'</span>'
      +(Number(v.tier)===2?'<span class="rg2-vtier">升级</span>':'')
      +'<div class="rg2-cicon big" aria-hidden="true">'+RG_VOUCH_ICON+'</div>'
      +'<b>'+esc(v.name)+'</b><span class="rg2-shopdesc">'+esc(v.desc||'')+'</span>'
      +'<button type="button" class="rg2-buy" data-rgact="buy" data-rgarg="'+esc(v.id)+'"'
      +((poorV||RG.pending)?' disabled':'')+'>'
      +(poorV?('还差 $'+((Number(v.cost)||0)-st.money-(Number(st.debtFloor)||0))):'买入 · 本局永久')+'</button></div>';
  });
  /* PC 补充包：货架 2 包位（服务端 sh.packs 数组逐位下发，含尺寸/选张数）；
     待选包优先给「继续选包」卡，其余包位仍可见但买不了（服务端一包未选完）。 */
  var fullJ=(st.jokers||[]).length>=(Number(st.jokerCap)||5);
  var packCards='';
  if(pending.length){
    var pk0=(sh.pendingPackName||rgPackName((pending[0]||{}).kind));
    var pch=Number(sh.pendingPackChoose)||1;
    packCards+='<div class="rg2-shopcard rg2-pack-shop" data-rgid="packpending" style="--rg2-i:3">'
      +'<span class="rg2-price">已购</span><div class="rg2-cicon big" aria-hidden="true">🎁</div>'
      +'<b>'+esc(pk0)+'待选</b><span class="rg2-shopdesc">'+pending.length+' 张里最多选 '+pch
      +' 张带走（其余弃掉；没拿满也按跳包计）</span>'
      +'<button type="button" class="rg2-buy" data-rgact="openpack"'
      +(RG.pending?' disabled':'')+'>继续选包 →</button></div>';
  }
  (sh.packs||[]).forEach(function(p){
    var poorP=(st.money+(Number(st.debtFloor)||0))<Number(p.cost||0);
    var ch=Number(p.choose)||1;
    var sz=Number(p.size)||0;
    var sizeCls=sz>=5?' rg2-pack-jumbo':(ch>1?' rg2-pack-mega':'');
    /* 槽位按内容 kind 对应：小丑包看小丑槽、标准包无槽位限制、其余看消耗品槽 */
    var kindFull=(p.kind==='joker')?fullJ:((p.kind==='card')?false:fullC);
    packCards+='<div class="rg2-shopcard rg2-pack-shop'+sizeCls+'" data-rgid="pack:'+esc(p.key)+'" style="--rg2-i:'+(3+Number(p.slot||0))+'">'
      +'<span class="rg2-price">'+(p.free?'免费':('$'+p.cost))+'</span>'
      +'<span class="rg2-pksize">'+sz+' 张 · 选 '+ch+'</span>'
      +'<div class="rg2-cicon big" aria-hidden="true">'+esc(p.icon||'🎁')+'</div>'
      +'<b>'+esc(p.name||rgPackName(p.kind))+'</b><span class="rg2-shopdesc">'+esc(p.desc||'')+'</span>'
      +'<button type="button" class="rg2-buy" data-rgact="buy_pack" data-rgarg="'+Number(p.slot||0)+'"'
      +((poorP||RG.pending||pending.length||kindFull)?' disabled':'')+'>'
      +(pending.length?'先开完待选包':(poorP?('还差 $'+(Number(p.cost||0)-st.money-(Number(st.debtFloor)||0)))
        :(kindFull?(p.kind==='joker'?'小丑槽已满':'槽满 · 先用一张')
        :(p.free?('免费 · 选 '+ch+' 张'):(ch>1?('购买 · 选 '+ch+' 张'):'购买 · 选 1 张')))))+'</button></div>';
  });
  var packCard=packCards;
  var active='';
  if(free) active+='<div class="rg2-tagactive">优惠券生效 · 本店小丑免费</div>';
  if(sh.rerollCost===0) active+='<div class="rg2-tagactive">D6 生效 · 本店首次重掷免费</div>';
  /* 商店信息架构（2026-11-14 用户拍板 + T4 提现屏）：本关入账明细移到过关后的
     提现屏（Balatro Cash Out 式），商店左栏只留招牌 / 下一关按钮 / 可用余额——
     「入账 $9」与「钱包 $2」并排容易被误读成两笔可用的钱。
     P7-3：原「升级牌型」整块移除（升级改由星球卡承担），货架 = 2 小丑 +
     1 消耗品 + 1 补充包。 */
  h_set('<div class="tbl rg-tbl rg2-tbl" id="rgTable"><div class="rg2-shop">'
    +'<aside class="rg2-shopaside">'
    +'<div class="rg2-sign"><div class="rg2-kicker">'+(st.endless?'ENDLESS':'ANTE '+st.ante)+'</div>'
    +'<b>SHOP</b><small>来变强吧！</small></div>'
    +'<div class="rg2-panel rg2-cashout"><div class="rg2-kicker">CLEARED · 下一关</div>'
    +'<button type="button" class="btn primary rg2-next" data-rgact="next"'+lock
    +(pending.length?' disabled title="先把补充包选完"':'')
    +'>下一关 →</button></div>'
    /* 2026-11-16：商店是买对策的地方，Boss 情报和「换个 Boss」就该在这里。
       2026-11-17 用户拍板：重骰只在这里（进 Boss 关之前）换**预告** bossNext；
       打完小盲/大盲的商店 blindNo 是 0/1 → 显示预告并可换；Boss 关内 can 恒 false。
       （旧写法把可换条件绑在 blindNo===2：那是打完 Boss 的商店，roundScore>0
       永远换不了，等于按钮从来没出现过。） */
    +(function(){
      var nb=(st.blindNo===2)?st.boss:st.bossNext;
      if(!nb) return '';
      var rr=st.bossReroll||{};
      return '<div class="rg2-panel rg2-nb"><div class="rg2-kicker">'
        +(st.blindNo===2?'下一关 · BOSS':'本 ANTE · BOSS 预告')+'</div>'
        +'<div class="rg2-nbname">'+esc(nb.name)+'</div>'
        +'<div class="rg2-nbdesc">'+esc(nb.desc||'')+'</div>'
        +(rr.can?('<button type="button" class="rg2-reroll rg2-rerollboss" data-rgact="reroll_boss"'+lock
          +'>换个 Boss（$'+rr.cost+' · 剩 '+rr.left+' 次）</button>'):'')
        +'</div>';
    })()
    +'<div class="rg2-wallet"><small>可用余额</small><b class="rg-money" id="rgMoney" data-v="'
    +st.money+'">$'+st.money+'</b></div>'
    +rgTagsPanelHtml(st,'暂无标签')
    +rgVouchersPanelHtml(st,'买下「信物」就是本局永久加成')
    +'<button type="button" class="rg2-link rg2-typelink" data-rgact="types">牌型一览 <span>当前等级 ›</span></button>'
    +'<button type="button" class="rg2-link rg2-typelink" data-rgact="dex">收藏图鉴 <span>查看 ›</span></button>'
    +'</aside>'
    +'<section class="rg2-shopgoods">'
    +'<div class="rg2-panel rg2-owned"><div class="rg2-order-head"><div class="rg2-kicker">OWNED · '
    +st.jokers.length+' / '+(Number(st.jokerCap)||5)
    +' <span class="rg2-ownedhint">点「卖」可以换钱</span></div>'+rgOrderButton(st)+'</div>'
    +'<div class="rg2-jrow rg-jrow" id="rgJrow">'+rgJrowHtml(st)+'</div>'
    +rgConsRowHtml(st)+'</div>'
    +'<div class="rg2-panel rg2-shelfbox">'
    +'<div class="rg2-shelfhead"><div class="rg2-kicker">货架 · 小丑 / 消耗品 / 补充包</div>'
    +'<button type="button" class="rg2-reroll" data-rgact="reroll"'+lock+'>重掷 $'+sh.rerollCost+'</button></div>'
    +active
    +'<div class="rg2-shelf">'+(cards+consCard+packCard+vchCard||'<span class="rg2-shophint">这店的好东西卖完了，重掷或下一关走人</span>')+'</div>'
    +'</div>'
    +'<p class="rg2-shopfoot">小丑槽 '+st.jokers.length+' / '+(Number(st.jokerCap)||5)
    +' · 消耗品槽 '
    +(st.consumables||[]).length+' / '+(Number(st.consCap)||2)
    +' · 重掷起价 $'+(Number(sh.rerollBase)||5)+'（每次 +$1）'
    +(st.poolLeft!=null?' · 未出小丑 '+st.poolLeft:'')+'</p>'
    +'</section></div></div>');
}
/* RW 难度奖励层（2026-11-18）：首通 key → 展示名（stake:7 → 赌注金、
   challenge:blast_off → 挑战·冲出大气层、cc:5 → 合约 Lv.5）。挑战名从
   开局页缓存的 RG.challenges 里查（没缓存就回退 id，不阻塞渲染）。 */
function rgRewardLabel(key){
  var m=String(key||'').split(':');
  if(m[0]==='stake') return '赌注'+({1:'红',2:'绿',3:'黑',4:'蓝',5:'紫',6:'橙',7:'金'}[m[1]]||('#'+m[1]));
  if(m[0]==='challenge'){
    var d=rgChallengeById(m[1]);
    return '挑战·'+((d&&d.name)||m[1]);
  }
  if(m[0]==='cc') return '合约 Lv.'+m[1];
  return String(key||'');
}
/* v4 §5 终局 rewards 行按 kind 分流：kind:"first" 保留原「首通奖励」行样式
   （first=false = 重复通关只展示不发 →（已领））；bounty=高难津贴（本次）/
   mastery=牌组精通 / pure=纯净通关 / phase=多阶段迎战都是本次直接入账的
   「直接发」项，单独一行 + 分级标签，与一次性首通一眼分开。 */
function rgOverRewardsRows(rewards){
  var firsts=[], granted=[];
  (rewards||[]).forEach(function(r){
    if(r&&String(r.kind||'first')==='first') firsts.push(r);
    else if(r) granted.push(r);
  });
  var out='';
  if(firsts.length)
    out+='<div><small>首通奖励</small><b>'+esc(firsts.map(function(r){
      return rgRewardLabel(r.key)+' +'+rgBig(r.pts||0)+(r.first?'':'（已领）');
    }).join(' / '))+'</b></div>';
  if(granted.length){
    var KIND_CN={bounty:'高难津贴',mastery:'牌组精通',pure:'纯净通关',phase:'多阶段迎战'};
    out+='<div><small>难度奖励 · 本次入账</small><b>'+esc(granted.map(function(r){
      var label=KIND_CN[String(r.kind)]||'奖励';
      return label+' +'+rgBig(r.pts||0);
    }).join(' / '))+'</b></div>';
  }
  return out;
}
function rgPaintOver(){
  var st=RG.st||{}, deck=st.deck||{};
  h_set('<div class="tbl rg-tbl rg2-tbl rg-dead" id="rgTable">'
    +'<div class="solo-result rg-over rg2-over"><div class="rg2-kicker">RUN ENDED</div>'
    +'<div class="rg2-deadbig">GAME OVER</div>'
    /* 四项都来自服务端 public_state，不用历史最佳冒充本局成绩 */
    +'<div class="rg2-report">'
    +'<div><small>牌组</small><b>'+esc(deck.name||'普通牌组')+'</b></div>'
    +'<div><small>赌注难度</small><b>'+esc((st.stake&&st.stake.name)||'白色赌注')+'</b></div>'
    +(st.challenge&&st.challenge.name
      ?('<div><small>挑战</small><b>'+esc(st.challenge.name)
        +(st.chWon?' · 目标达成':'')+'</b></div>'):'')
    +(st.cc&&((st.cc.debuffs||[]).length||(st.cc.buffs||[]).length)
      ?('<div><small>危机合约</small><b>合约 Lv.'+Number(st.cc.risk||0)
        +' · 剩 '+Number(st.cc.left||0)+' 点</b></div>'):'')
    +(st.item&&st.item.name
      ?('<div><small>携带道具</small><b>'+esc((st.item.icon?st.item.icon+' ':'')
        +st.item.name)+'</b></div>'):'')
    +(st.drop&&st.drop.name
      ?('<div><small>掉落</small><b>'+esc((st.drop.icon?st.drop.icon+' ':'')
        +st.drop.name)+'</b></div>'):'')
    /* RW：本局达成的奖励行（v4：首通与「直接发」难度奖励按 kind 分流） */
    +rgOverRewardsRows(st.rewards)
    +'<div><small>最深抵达</small><b>第 '+(Number(st.depth)||1)+' 层</b></div>'
    +'<div><small>本局累计</small><b>+'+rgBig(st.earned||0)+' 分</b></div>'
    +'<div><small>最高一手</small><b>'+rgBig(st.maxHand||0)+' 分</b></div>'
    +(st.pure?'<div><small>本局口径</small><b>纯净局 · 无赌注/挑战/合约/道具</b></div>':'')
    +'</div>'
    +'<p>积分在终局一次性入账；榜单按最深层数与最高伤害计。</p>'
    +'<div class="rg2-homebtns"><button type="button" class="btn primary" data-rgact="new">再来一局</button>'
    +'<button type="button" class="btn" data-rgact="lbhome">看排行榜</button>'
    +'<button type="button" class="btn" data-go="home">回首页</button></div></div></div>');
}
/* ---------- 牌组选择（2026-11-15） ---------- */
function rgDefaultDeck(){
  return {id:'normal',name:'普通牌组',desc:'标准 52 张，无额外效果',color:'#8B998F'};
}
function rgDeckColor(d){
  var c=String((d&&d.color)||'');
  return /^#[0-9a-fA-F]{6}$/.test(c)?c:'#8B998F';
}
function rgDeckById(id){
  var arr=RG.decks||[];
  for(var i=0;i<arr.length;i++) if(String(arr[i].id)===String(id)) return arr[i];
  return rgDefaultDeck();
}
function rgLoadDecks(){
  if(RG.decks||RG.decksLoading) return;
  RG.decksLoading=true;
  rgPost('decks',{},function(err,d){
    RG.decksLoading=false;
    RG.decks=(!err&&d&&d.decks&&d.decks.length)?d.decks:[rgDefaultDeck()];
    if(!RG.decks.some(function(x){ return String(x.id)===String(RG.deckSel); }))
      RG.deckSel='normal';
    if(RG.st==null&&S.view==='rogue') rgPaintHome();
  });
}
/* 牌组数值摘要：基础值照服务端 rogue_core 常量口径
   （HANDS_PER_BLIND=4 / BASE_DISCARDS=3 / BASE_HAND_SIZE=8 /
   START_MONEY=4 / MAX_JOKERS=5）。仅开局页展示，不参与任何权威判定；
   权威参数始终由服务端 deckDef + deck_param() 计算。 */
var RG_BASE_STATS={hands:4,discards:3,hand:8,money:4,slots:5};
function rgDeckStats(d){
  var p=(d&&d.param)||{},b=RG_BASE_STATS;
  function val(k,base){ var n=Number(p[k]); return (isFinite(n)?n:0)+base; }
  var hands=val('hands',b.hands),discards=val('discards',b.discards);
  var hand=val('hand_size',b.hand),slots=val('joker_slots',b.slots),money=val('money_start',b.money);
  var cons=val('consumable_slots',2);
  var bits=[hands+' 手',discards+' 弃'];
  if(hand!==b.hand) bits.push(hand+' 张起手');
  if(slots!==b.slots) bits.push(slots+' 小丑槽');
  if(cons!==2) bits.push(cons+' 消耗品槽');
  if(money!==b.money) bits.push('$'+money+' 起手');
  if(d&&d.no_interest) bits.push('无利息');
  if(d&&d.plasma) bits.push('筹码倍率取平均');
  var sv=Number((d&&d.start_vouchers||[]).length||0);
  var sc=Number((d&&d.start_consumables||[]).length||0);
  var st=Number((d&&d.start_tags||[]).length||0);
  if(sv) bits.push('信物×'+sv);
  if(sc) bits.push('消耗品×'+sc);
  if(st) bits.push('标签×'+st);
  return bits.join(' · ');
}
/* 牌型速查：数值唯一来源 MOCK_BASE（与服务端 rogue_core 冻结表一致），
   不再在规则文案里硬抄一遍 9 组数字。 */
function rgTypeGridHtml(){
  var keys=['high_card','pair','two_pair','trips','straight','flush','full_house','quads','straight_flush'];
  return '<div class="rg2-typegrid">'+keys.map(function(k){
    var v=MOCK_BASE[k]||[0,0];
    return '<div class="rg2-typecell"><span>'+TYPE_CN[k]+'</span>'
      +'<b>'+v[0]+'<i>×</i>'+v[1]+'</b></div>';
  }).join('')+'</div>';
}
/* 牌组展示卡的水印：与封面 ART.cards 同一口径——内联 SVG、currentColor、
   无框无底、低透明度。色相由卡片的 --dc 给，六套牌组各一色，切换即变。 */
function rgDeckArt(){
  return '<span class="rg2-decksvg" aria-hidden="true">'
    +'<svg viewBox="0 0 200 120" fill="none" stroke="currentColor" stroke-width="2" '
    +'stroke-linecap="round" stroke-linejoin="round">'
    +'<rect x="18" y="16" width="66" height="88" rx="7" transform="rotate(-11 51 60)" opacity=".38"/>'
    +'<rect x="40" y="12" width="66" height="88" rx="7" transform="rotate(7 73 56)" opacity=".62"/>'
    +'<rect x="62" y="10" width="66" height="88" rx="7" fill="currentColor" fill-opacity=".08"/>'
    +'<path d="M78 32h34M78 45h24M78 58h30" opacity=".75"/>'
    +'<circle cx="95" cy="80" r="9" fill="currentColor" fill-opacity=".3" stroke="none"/>'
    +'</svg></span>';
}
/* 2026-11-18 视觉批：5 张设置卡的统一模板（92px 定高 / 20px 图标 / 状态 / 动词）
   图标颜色只由 data-state 决定：''=未配置(灰) / done=已配置(青) / risk=有风险(红)
   锁定（挑战局）走 disabled，动词变灰、不显示箭头后的可点暗示。
   v4 §7 身份色：o.tone 传数据色（hex）时内联覆盖 --tone 三件套，左边框/图标
   容器/右下渐晕全部跟数据色（蓝牌组就是蓝边蓝图标）；优先级高于 data-tone
   token（内联 style > 样式表），没传 tone 的卡照旧走 token。 */
function rgToneStyle(hex){
  var m=/^#([0-9a-fA-F]{6})$/.exec(String(hex||''));
  if(!m) return '';
  var n=parseInt(m[1],16), r=(n>>16)&255, g=(n>>8)&255, b=n&255;
  return '--tone:'+m[0]+';--tone-bg:rgba('+r+','+g+','+b+',.16)'
    +';--tone-veil:rgba('+r+','+g+','+b+',.09)';
}
function rgSetupCard(o){
  var st=o.state||'idle';
  /* v3：动词按状态分化——idle（未配置）显示「选择」，已配置/已更换显示「更换」 */
  var verb=(st==='idle')?'选择':'更换';
  var toneStyle=o.tone?rgToneStyle(o.tone):'';
  return '<button type="button" class="setup-card'+(o.decor?' setup-card--decor':'')+'" data-rgact="'+o.act+'"'
    +' aria-haspopup="dialog" data-state="'+st+'"'
    +(o.decor?' data-tone="'+o.decor+'"':'')
    +(toneStyle?' style="'+toneStyle+'"':'')
    +(o.locked?' disabled title="'+esc(o.lockTip||'')+'"':'')
    +'>'
    +'<span class="setup-ico ico-box"><svg class="ico" aria-hidden="true" focusable="false"><use href="#icon-'+o.icon+'"/></svg></span>'
    +'<span class="setup-body">'
    +'<span class="label">'+esc(o.label)+'</span>'
    +'<span class="value">'+esc(o.value)+'</span>'
    +'<span class="desc" title="'+esc(o.tip||o.desc||'')+'">'+esc(o.desc||'')+'</span>'
    +'</span>'
    +'<span class="action">'+verb
    +(o.locked?'':'<svg class="ico ico--xs" aria-hidden="true" focusable="false"><use href="#icon-chevron"/></svg>')
    +'</span>'
    +(o.decor?'<svg class="decor" aria-hidden="true" focusable="false"><use href="#decor-'+o.decor+'"/></svg>':'')
    +'</button>';
}

function rgDeckPickHtml(locked){
  var d=rgDeckById(RG.deckSel);
  var plain=String((d&&d.id)||'normal')==='normal';
  return rgSetupCard({
    act:'deckpick', icon:'cards', label:'牌组', value:(d&&d.name)||'普通牌组', decor:'cards',
    tone:rgDeckColor(d),
    desc:rgDeckStats(d), tip:(d&&d.desc)||'', locked:locked,
    lockTip:'挑战自带牌组，开局由挑战决定',
    state:locked?'idle':(plain?'idle':'done')
  });
}

function rgDeckBadge(d){
  if(!d||!d.name) return '';
  return '<div class="rg2-deckbadge" title="'+esc(d.desc||'')+'">'
    +'<i style="--dc:'+rgDeckColor(d)+'" aria-hidden="true"></i>'
    +'<span>'+esc(d.name)+'</span></div>';
}
/* 牌组选择弹层（开局页入口；全部可选，不做解锁/成就门槛） */
function rgPaintDecks(){
  var host=$('rgModalHost'); if(!host) return;
  var decks=RG.decks||[];
  var cells=decks.map(function(d){
    var on=String(d.id)===String(RG.deckSel);
    var mastered=RG.rewardsDone&&!RG.rewardsAnon&&rgClaimed('deck:'+d.id);
    return '<button type="button" class="rg2-deckopt'+(on?' sel':'')+'"'
      +' data-rgdeck="'+esc(d.id)+'" aria-pressed="'+on+'"'
      +' style="--dc:'+rgDeckColor(d)+'">'
      +'<b>'+esc(d.name)+'</b><span>'+esc(d.desc||'')+'</span>'
      +'<small class="rg2-deckstat">'+esc(rgDeckStats(d))+'</small>'
      +(mastered?'<span class="rg2-claimchips"><span class="rg2-claimchip done">✓ 已精通</span></span>':'')
      +'<em>'+(on?'已选择':'选择这副')+'</em></button>';
  }).join('');
  host.innerHTML=rgModalShell('选择牌组',
    '<div class="rg2-deckintro">牌组会改变开局的手数/弃牌/小丑槽等基础参数；开局后本局不能更换。</div>'
    +'<div class="rg2-deckgrid">'+(cells||'<p class="hint">牌组加载中…</p>')+'</div>');
}

/* ---------- 赌注难度（S1，2026-11-17）：布局/交互完全复用牌组选择的那套
   （rg2-deckpick / rg2-deckopt / rg2-deckbadge 同款类名 + --dc 色），只差
   文案与数据源；难度累积式，选得越高前面所有档的限制全部生效。 ---------- */
function rgDefaultStake(){
  return {id:'white',num:0,name:'白色赌注',desc:'标准难度，没有任何额外限制',color:'#EDE7D8'};
}
function rgStakeColor(d){
  var c=String((d&&d.color)||'');
  return /^#[0-9a-fA-F]{6}$/.test(c)?c:'#EDE7D8';
}
function rgStakeById(id){
  var arr=RG.stakes||[];
  for(var i=0;i<arr.length;i++) if(String(arr[i].id)===String(id)) return arr[i];
  return rgDefaultStake();
}
function rgLoadStakes(){
  if(RG.stakes||RG.stakesLoading) return;
  RG.stakesLoading=true;
  rgPost('stakes',{},function(err,d){
    RG.stakesLoading=false;
    RG.stakes=(!err&&d&&d.stakes&&d.stakes.length)?d.stakes:[rgDefaultStake()];
    if(!RG.stakes.some(function(x){ return String(x.id)===String(RG.stakeSel); }))
      RG.stakeSel='white';
    if(RG.st==null&&S.view==='rogue') rgPaintHome();
  });
}
/* 赌注摘要：本档序号 + 累积说明；详细修饰符在 desc 与 note 里（服务端权威） */
function rgStakeStats(d){
  var n=Number(d&&d.num)||0;
  return '难度 '+(n+1)+' / 8'+(n>0?' · 含前 '+n+' 档全部限制':'');
}
function rgStakePickHtml(locked){
  var d=rgStakeById(RG.stakeSel)||rgDefaultStake();
  var base=(rgDefaultStake()||{}).id;
  var harder=String((d||{}).id||base)!==String(base);
  return rgSetupCard({
    act:'stakepick', icon:'steps', label:'赌注难度', value:(d&&d.name)||'白色赌注', decor:'steps',
    tone:rgStakeColor(d),
    desc:rgStakeStats(d), tip:(d&&d.desc)||'', locked:locked,
    lockTip:'挑战自带难度，开局由挑战决定',
    state:locked?'idle':(harder?'risk':'idle')
  });
}

function rgStakeBadge(s){
  var d=s||rgDefaultStake();
  if(!d.name) return '';
  return '<div class="rg2-deckbadge" title="'+esc(d.desc||'')+'">'
    +'<i style="--dc:'+rgStakeColor(d)+'" aria-hidden="true"></i>'
    +'<span>'+esc(d.name)+'</span></div>';
}
/* 赌注选择弹层（开局页入口；全部可选，不做解锁门槛——本站无跨局解锁系统） */
function rgPaintStakes(){
  var host=$('rgModalHost'); if(!host) return;
  var stakes=RG.stakes||[];
  var cells=stakes.map(function(d){
    var on=String(d.id)===String(RG.stakeSel);
    return '<button type="button" class="rg2-deckopt'+(on?' sel':'')+'"'
      +' data-rgstake="'+esc(d.id)+'" aria-pressed="'+on+'"'
      +' style="--dc:'+rgStakeColor(d)+'">'
      +'<b>'+esc(d.name)+'</b><span>'+esc(d.desc||'')+'</span>'
      +'<small class="rg2-deckstat">'+esc(rgStakeStats(d))+'</small>'
      +'<span class="rg2-claimchips">'
      +rgFirstChip('stake:'+(Number(d.num)||0), d.first_pts)+rgRepeatChip(d.repeat_pts)
      +'</span>'
      +'<em>'+(on?'已选择':'选择这档')+'</em></button>';
  }).join('');
  host.innerHTML=rgModalShell('选择赌注难度',
    '<div class="rg2-deckintro">难度是累积式：选得越高，前面所有档的限制全部生效（商店小丑会带永恒/易逝/租借贴纸）；开局后本局不能更换。</div>'
    +'<div class="rg2-deckgrid">'+(cells||'<p class="hint">难度列表加载中…</p>')+'</div>');
}

/* ---------- 挑战牌组（C1，2026-11-17）：交互完全复用牌组/赌注选择那套
   （rg2-deckpick / rg2-deckopt / rg2-deckbadge 同款类名 + --dc 色）。挑战是
   数据文件驱动的特殊开局：自带牌组/赌注/起始构筑与规则修饰，目标由服务端
   state.challenge 下发、达成读 state.chWon。空选择 = 普通开局，零影响。 ---------- */
function rgChColor(d){
  var c=String((d&&d.color)||'');
  return /^#[0-9a-fA-F]{6}$/.test(c)?c:'#8B998F';
}
function rgChallengeById(id){
  var arr=RG.challenges||[];
  for(var i=0;i<arr.length;i++) if(String(arr[i].id)===String(id)) return arr[i];
  return null;
}
function rgLoadChallenges(){
  if(RG.challenges||RG.challengesLoading) return;
  RG.challengesLoading=true;
  rgPost('challenges',{},function(err,d){
    RG.challengesLoading=false;
    RG.challenges=(!err&&d&&d.challenges&&d.challenges.length)?d.challenges:[];
    if(RG.challengeSel&&!rgChallengeById(RG.challengeSel)) RG.challengeSel='';
    if(RG.st==null&&S.view==='rogue') rgPaintHome();
  });
}
/* 挑战摘要：规则修饰逐条缩写 + 目标（详细写在 desc，弹层里展示全文） */
function rgChallengeSummary(d){
  var r=(d&&d.rules)||{}, g=(d&&d.goal)||{}, bits=[];
  function num(k,base,label){
    var n=Number(r[k]); if(!isFinite(n)||!n) return;
    bits.push(label+(n>0?'+':'')+n);
  }
  num('hands',0,'手'); num('discards',0,'弃'); num('hand_size',0,'起手');
  num('joker_slots',0,'槽'); num('money_start',0,'$');
  var br=r.blind_reward||{};
  if(br.small===0&&br.big===0) bits.push('小盲大盲无奖励');
  else if(br.small===0) bits.push('小盲无奖励');
  else if(br.big===0) bits.push('大盲无奖励');
  if(r.interest_cap===0) bits.push('无利息');
  if(r.no_hand_money) bits.push('剩手无钱');
  if(r.no_shop_jokers) bits.push('商店无小丑');
  if(r.all_jokers_eternal) bits.push('小丑全永恒');
  if(r.debuff_played) bits.push('打过即削弱');
  if(r.chips_cap_money) bits.push('筹码≤现金');
  if(r.hand_size_base) bits.push('起手 '+(Number(r.hand_size_base)||0));
  if(r.hand_size_money_div) bits.push('每 $'+(Number(r.hand_size_money_div)||5)+' 手牌 '+(Number(r.hand_size_money_step)||-1));
  if(r.face_down_chance) bits.push('1/'+(Number(r.face_down_chance)||4)+' 面朝下');
  if(r.discard_cost) bits.push('弃牌 $'+(Number(r.discard_cost)||0));
  if(r.price_step) bits.push('每次购买 +$'+(Number(r.price_step)||0));
  if(r.joker_lock_ante) bits.push('Ante '+(Number(r.joker_lock_ante)||0)+' 后锁槽');
  if(r.card_enh) bits.push('全牌 '+(r.card_enh==='glass'?'玻璃':r.card_enh));
  if(r.card_seal) bits.push('全牌红封');
  if(r.card_enh_face) bits.push('人头变'+(r.card_enh_face==='stone'?'石头':r.card_enh_face));
  if(r.ban_hand_types&&r.ban_hand_types.length)
    bits.push('禁 '+r.ban_hand_types.map(function(t){ return TYPE_CN[t]||t; }).join('/'));
  if(r.ban_jokers&&r.ban_jokers.length) bits.push('禁 '+r.ban_jokers.length+' 张小丑');
  if(r.ban_vouchers&&r.ban_vouchers.length) bits.push('禁 '+r.ban_vouchers.length+' 张信物');
  if(r.ban_bosses&&r.ban_bosses.length) bits.push('禁 '+r.ban_bosses.length+' 个 Boss');
  if(r.ban_packs&&r.ban_packs.length) bits.push('禁 '+r.ban_packs.length+' 种包');
  if(r.ban_tags&&r.ban_tags.length) bits.push('禁 '+r.ban_tags.length+' 种标签');
  if(r.ban_consumables&&r.ban_consumables.length) bits.push('禁 '+r.ban_consumables.length+' 张消耗品');
  if(r.force_boss) bits.push('Boss 固定');
  if(r.no_skip) bits.push('禁跳关');
  if(r.no_sell) bits.push('禁卖');
  if(r.no_reroll) bits.push('禁重掷');
  if(g.type==='depth') bits.push('目标第 '+(Number(g.n)||0)+' 层');
  else if(g.type==='hand_score') bits.push('单手 ≥'+(Number(g.n)||0)+' 分');
  else bits.push('目标打穿主局（八章）');
  return bits.join(' · ');
}
function rgChallengePickHtml(){
  var d=rgChallengeById(RG.challengeSel);
  if(!d){
    return rgSetupCard({
      act:'challengepick', icon:'flag', label:'挑战牌组', value:'不用挑战', decor:'flag',
      desc:'普通开局；挑一个挑战玩特殊规则', state:'idle'
    });
  }
  return rgSetupCard({
    act:'challengepick', icon:'flag', label:'挑战牌组', value:d.name, decor:'flag',
    tone:rgChColor(d),
    desc:rgChallengeSummary(d)
      +(Number(d.repeat_pts)>0?(' · 每次通关 +'+Number(d.repeat_pts)+' 分')
        :(Number(d.first_pts)>0?(' · 首通 +'+Number(d.first_pts)+' 分'):'')),
    tip:d.desc||'', state:'risk'
  });
}

/* 局内/终局的挑战徽章（复用 deckbadge 形状，色随挑战 --dc） */
function rgChallengeBadge(ch){
  if(!ch||!ch.name) return '';
  return '<div class="rg2-deckbadge" title="'+esc(ch.desc||'')+'">'
    +'<i style="--dc:'+rgChColor(ch)+'" aria-hidden="true"></i>'
    +'<span>'+esc((ch.icon?ch.icon+' ':'')+ch.name)+'</span></div>';
}
/* 挑战选择弹层（开局页入口；不做解锁门槛——本站无跨局解锁系统） */
function rgPaintChallenges(){
  var host=$('rgModalHost'); if(!host) return;
  var chs=RG.challenges||[];
  var noneOn=!RG.challengeSel;
  var cells='<button type="button" class="rg2-deckopt'+(noneOn?' sel':'')+'"'
    +' data-rgch="" aria-pressed="'+noneOn+'" style="--dc:#8B998F">'
    +'<b>不用挑战</b><span>普通开局，不带特殊规则。</span>'
    +'<em>'+(noneOn?'已选择':'选择')+'</em></button>';
  cells+=chs.map(function(d){
    var on=String(d.id)===String(RG.challengeSel);
    var st=d.start||{}, sv=[];
    if(st.jokers&&st.jokers.length) sv.push('小丑×'+st.jokers.length);
    if(st.vouchers&&st.vouchers.length) sv.push('信物×'+st.vouchers.length);
    if(st.consumables&&st.consumables.length) sv.push('消耗品×'+st.consumables.length);
    return '<button type="button" class="rg2-deckopt'+(on?' sel':'')+'"'
      +' data-rgch="'+esc(d.id)+'" aria-pressed="'+on+'"'
      +' style="--dc:'+rgChColor(d)+'">'
      +'<b>'+esc((d.icon?d.icon+' ':'')+d.name)+'</b><span>'+esc(d.desc||'')+'</span>'
      +'<small class="rg2-deckstat">'+esc(rgChallengeSummary(d))
      +(sv.length?(' · 起始 '+sv.join(' + ')):'')+'</small>'
      +'<span class="rg2-claimchips">'+rgTierChip(d.tier)
      +rgFirstChip('challenge:'+d.id, d.first_pts)+rgRepeatChip(d.repeat_pts)
      +'</span>'
      +'<em>'+(on?'已选择':'选择这个挑战')+'</em></button>';
  }).join('');
  host.innerHTML=rgModalShell('选择挑战',
    '<div class="rg2-deckintro">挑战是自带牌组/难度/起始构筑与特殊规则的特殊开局；开局后本局不能更换，目标写在卡上。</div>'
    +'<div class="rg2-deckgrid">'+cells+'</div>');
}

/* ---------- 危机合约（CC，2026-11-17）：开局前选 debuff 挣「合约点」，再花点
   选 buff。入口卡/徽章/终局行复用 deckpick/deckbadge 那套类名；弹层是两列
   （左 debuff 右 buff）+ 点数预算条 + 专精牌型 chips。数量/同轴/同类冲突在
   点选时就地拦下（有明确文案），预算/依赖/专精在「完成」时统一检查；服务端
   cc_check 仍是权威（违规 400，前端只是预检）。挑战选中时入口锁定。 ---------- */
function rgCCDef(id){
  var cc=RG.cc||{debuffs:[],buffs:[]};
  var rows=(cc.debuffs||[]).concat(cc.buffs||[]);
  for(var i=0;i<rows.length;i++) if(String(rows[i].id)===String(id)) return rows[i];
  return null;
}
function rgLoadCC(){
  if(RG.cc){
    /* 列表在手：清掉本地选择里的未知 id（数据文件变动后的脏选择） */
    var s=RG.ccSel, keep=function(id){ return !!rgCCDef(id); };
    s.debuffs=(s.debuffs||[]).filter(keep);
    s.buffs=(s.buffs||[]).filter(keep);
    if(s.specialty&&!rgCCDef('cc_specialty')) s.specialty='';
    if(RG.modal==='cc') rgPaintCC();
    return;
  }
  if(RG.ccLoading) return;
  RG.ccLoading=true;
  rgPost('cc',{},function(err,d){
    RG.ccLoading=false;
    RG.cc=(!err&&d&&(d.debuffs||d.buffs))?d:{debuffs:[],buffs:[]};
    rgLoadCC();                                /* 走上面的清洗 + 弹层重绘 */
  });
}
function rgCCCount(sel,kind){
  var n=0;
  (kind==='debuff'?(sel.debuffs||[]):(sel.buffs||[])).forEach(function(id){
    var d=rgCCDef(id);
    if(d&&d.kind===kind) n+=Number(kind==='debuff'?d.points:d.cost)||0;
  });
  return n;
}
/* 入口卡摘要：debuff/buff 条数 + 点数收支 + 专精牌型 */
function rgCCSummary(sel){
  if(!sel) return '';
  var nd=(sel.debuffs||[]).length, nb=(sel.buffs||[]).length;
  if(!nd&&!nb) return '';
  var bits=[];
  if(nd) bits.push('debuff '+nd+' 条 · +'+rgCCCount(sel,'debuff')+' 点');
  if(nb) bits.push('buff '+nb+' 条 · -'+rgCCCount(sel,'buff')+' 点');
  if(sel.specialty) bits.push('专精 '+(TYPE_CN[sel.specialty]||sel.specialty));
  return bits.join(' · ');
}
/* 开局页入口卡（挑战选中时锁定：挑战局禁选危机合约，服务端也拦） */
function rgCCPickHtml(locked){
  /* 挑战选中 = 本局合约不生效（服务端也拒收）。入口卡必须显示「挑战局禁用」，
     不能还挂着之前存的 Lv.X，否则玩家会以为合约照常生效。选择本身保留在
     RG.ccSel / localStorage，取消挑战后原样回来。 */
  if(locked){
    return rgSetupCard({
      act:'ccpick', icon:'stamp', label:'危机合约', value:'挑战局禁用', decor:'stamp',
      desc:'挑战局不能选危机合约；先取消挑战再改合约', locked:true,
      lockTip:'挑战局不能选危机合约；先取消挑战再改合约', state:'idle'
    });
  }
  var sel=RG.ccSel||{};
  var earn=rgCCCount(sel,'debuff')||0, spend=rgCCCount(sel,'buff')||0;
  var has=((sel.debuffs||[]).length||(sel.buffs||[]).length)>0;
  if(!has){
    return rgSetupCard({
      act:'ccpick', icon:'stamp', label:'危机合约', value:'不选合约', decor:'stamp',
      desc:'普通开局；选 debuff 挣合约点，再拿点买 buff', locked:locked,
      lockTip:'挑战局不能选危机合约', state:'idle'
    });
  }
  return rgSetupCard({
    act:'ccpick', icon:'stamp', label:'危机合约', value:'合约 Lv.'+earn, decor:'stamp',
    desc:rgCCSummary(sel)||'已选合约', tip:rgCCSummary(sel)||'', locked:locked,
    lockTip:'挑战局不能选危机合约；先取消挑战再改合约',
    state:locked?'idle':'risk'
  });
}

/* 局内左栏「合约 Lv.X」徽章（title 带全部条目与剩余点数） */
function rgCCBadge(cc){
  if(!cc) return '';
  var items=(cc.debuffs||[]).concat(cc.buffs||[]);
  if(!items.length) return '';
  var tip=items.map(function(x){
    return (x.icon?x.icon+' ':'')+(x.name||x.id)
      +(x.kind==='debuff'?(Number(x.points)>0?'（+'+x.points+' 点）':'')
        :(Number(x.cost)>0?'（-'+x.cost+' 点）':''));
  }).join(' · ');
  return '<div class="rg2-deckbadge rg2-ccbadge" style="--dc:#F0736F" title="'
    +esc('危机合约 · 剩 '+Number(cc.left||0)+' 点 · '+tip)+'">'
    +'<i aria-hidden="true"></i><span>合约 Lv.'+Number(cc.risk||0)+'</span></div>';
}
/* 完成前的硬伤检查（可修的组合问题不拦点选，只拦确认；数量/同轴/同类在
   点选时就地拦下，不会走到这里） */
function rgCCProblem(sel){
  if(!sel) return '';
  var earn=rgCCCount(sel,'debuff'), spend=rgCCCount(sel,'buff');
  if(spend>earn) return '合约点不够：还差 '+(spend-earn)+' 点，再加一条 debuff 或取消一条 buff';
  var items=(sel.debuffs||[]).concat(sel.buffs||[]);
  for(var i=0;i<items.length;i++){
    var d=rgCCDef(items[i]);
    var req=d&&d.param&&d.param.requires_buff;
    if(req&&!((sel.buffs||[]).indexOf(req)>=0)){
      var r=rgCCDef(req);
      return '「'+(d.name||items[i])+'」需要同时选择「'+(r?r.name:req)+'」';
    }
  }
  if((sel.buffs||[]).indexOf('cc_specialty')>=0&&!sel.specialty)
    return '专精还需要在下面选一种基础牌型';
  return '';
}
/* 单卡互斥提示：返回已选中的冲突条目（同轴反向 / 同 category），
   没有冲突返回 null。把「点了没反应」提前变成可见的锁定态。 */
function rgCCBlock(sel,d){
  if(!sel||!d) return null;
  var all=(sel.debuffs||[]).concat(sel.buffs||[]);
  for(var k=0;k<all.length;k++){
    var o=rgCCDef(all[k]);
    if(!o||String(o.id)===String(d.id)) continue;
    if(o.axis&&d.axis&&o.axis===d.axis&&o.kind!==d.kind)
      return {name:o.name||o.id, why:'同轴反向'};
    if(o.category&&d.category&&o.category===d.category)
      return {name:o.name||o.id, why:'同类别只选一条'};
  }
  return null;
}
function rgCCToggle(id){
  if(!RG.ccTmp) return;
  var d=rgCCDef(id);
  if(!d) return;
  var sel=RG.ccTmp;
  var list=d.kind==='debuff'?sel.debuffs:sel.buffs;
  var i=(list||[]).indexOf(id);
  if(i>=0){                                  /* 取消选择（连带清专精） */
    list.splice(i,1);
    if(id==='cc_specialty') sel.specialty='';
    rgPaintCC();
    return;
  }
  if(d.kind==='debuff'&&sel.debuffs.length>=3){ rgMsg('危机合约最多选 3 条 debuff',true); return; }
  if(d.kind==='buff'&&sel.buffs.length>=2){ rgMsg('危机合约最多选 2 条 buff',true); return; }
  var all=sel.debuffs.concat(sel.buffs);
  for(var k=0;k<all.length;k++){
    var o=rgCCDef(all[k]);
    if(!o) continue;
    if(o.axis&&d.axis&&o.axis===d.axis&&(o.kind!==d.kind)){
      rgMsg('「'+o.name+'」与「'+d.name+'」同在 '+o.axis+' 轴，不能同选',true); return;
    }
    if(o.category&&d.category&&o.category===d.category){
      rgMsg('「'+o.name+'」与「'+d.name+'」同为 '+d.category+' 类，只选一条',true); return;
    }
  }
  list.push(id);
  rgPaintCC();
}
/* v4 §6.3 合约弹窗首通/津贴小字：按当前已选 debuff 算出的合约 Lv 对应——
   Lv1-5 显示首通积分（20/40/80/120/200，Lv5+ 统一 cc:5 查已领），Lv6+ 显示
   每次通关 +20×Lv（公开数据）。未登录态只写「首通可领」不给数字。
   服务端 cc_first_reward 的表在这里只用于展示；权威发放仍以终局结算为准。 */
function rgCCRewardLine(earn){
  var lv=Number(earn)||0;
  if(lv<=0||!RG.rewardsDone) return '';
  if(lv<=5){
    var pts={1:20,2:40,3:80,4:120,5:200}[lv]||0;
    if(RG.rewardsAnon) return '<div class="cc-first">合约 Lv.'+lv+' · 首通可领</div>';
    var got=rgClaimed('cc:'+(lv>=5?5:lv));
    return '<div class="cc-first">合约 Lv.'+lv+' · 首通 +'+pts
      +(got?'（已领 ✓）':'（未领）')+'</div>';
  }
  return '<div class="cc-first">合约 Lv.'+lv+' · 每次通关 +'+(20*lv)+'</div>';
}
/* CC 选择弹层：顶部预算条 + 左 debuff 右 buff 两列 + 专精 chips + 完成按钮。
   点选即改 RG.ccTmp（工作副本），「完成」才落 RG.ccSel；关闭弹层即弃。 */
function rgPaintCC(){
  var host=$('rgModalHost'); if(!host) return;
  var cc=RG.cc||{debuffs:[],buffs:[]};
  var sel=RG.ccTmp||RG.ccSel||{debuffs:[],buffs:[]};
  var earn=rgCCCount(sel,'debuff')||0, spend=rgCCCount(sel,'buff')||0;
  var left=Math.max(0,earn-spend);
  var prob=rgCCProblem(sel);
  var tab=(RG.ccTab==='buff')?'buff':'debuff';
  var nOn=(sel.debuffs||[]).length+(sel.buffs||[]).length;

  /* 单卡三态：可选 / 已选 / 点数不足（点数不足不铺说明，改「需 N 点」chip + 整卡降透明） */
  function cell(d){
    var deb=d.kind==='debuff';
    var on=((deb?sel.debuffs:sel.buffs)||[]).indexOf(d.id)>=0;
    var need=deb?(Number(d.points)||0):(Number(d.cost)||0);
    var blk=on?null:rgCCBlock(sel,d);
    var poor=!on&&!blk&&!deb&&need>left;
    var pick=on?'已选择':(blk?('与「'+blk.name+'」互斥'):(poor?('需 '+need+' 点'):'选择'));
    return '<button type="button" class="cc-card '+(deb?'debuff':'buff')
      +(on?' is-on':'')+(poor?' is-poor':'')+(blk?' is-locked':'')+'" data-rgcc="'+esc(d.id)+'"'
      +' aria-pressed="'+on+'"'
      +(blk?' aria-disabled="true" title="'+esc(blk.name+'：'+blk.why)+'"':'')
      +(poor?' disabled title="合约点不够：还差 '+(need-left)+' 点"':'')+'>'
      +'<span class="cc-pts">'+(deb?'+':'-')+need+'</span>'
      +'<b class="cc-name">'+esc(d.name)+'</b>'
      +'<span class="cc-desc">'+esc(d.desc||'')+'</span>'
      +'<span class="cc-pick">'+pick+'</span></button>';
  }
  function col(rows,label,kind,note){
    var tipNote=note;
    if(kind==='buff'&&left<=0) tipNote='先在左侧选 debuff 挣点 →';
    return '<section class="cc-col" data-kind="'+kind+'">'
      +'<header class="cc-h '+kind+'">'+label+'<span>'+esc(tipNote)+'</span></header>'
      +'<div class="cc-list">'+(rows.map(cell).join('')||'<p class="hint">暂无可选</p>')+'</div></section>';
  }

  var sp='';
  if((sel.buffs||[]).indexOf('cc_specialty')>=0){
    var types=['pair','two_pair','trips','straight','flush','full_house','quads','straight_flush'];
    sp='<div class="cc-sp"><small>专精牌型 · 开局该牌型 +1 级</small>'
      +types.map(function(t){
        var on=sel.specialty===t;
        return '<button type="button" class="cc-spchip'+(on?' sel':'')+'" data-rgccsp="'+t
          +'" aria-pressed="'+on+'">'+esc(TYPE_CN[t]||t)+'</button>';
      }).join('')+'</div>';
  }

  var tabs='<div class="cc-tabs" role="tablist" aria-label="危机合约分类">'
    +'<button type="button" class="cc-tab'+(tab==='debuff'?' on':'')+'" data-rgact="cctab"'
    +' data-rgarg="debuff" role="tab" aria-selected="'+(tab==='debuff')+'">DEBUFF · 给点<span class="n">'+earn+'</span></button>'
    +'<button type="button" class="cc-tab'+(tab==='buff'?' on':'')+'" data-rgact="cctab"'
    +' data-rgarg="buff" role="tab" aria-selected="'+(tab==='buff')+'">BUFF · 花点'
    +(left<=0?'<span class="n">→</span>':'<span class="n">'+spend+'</span>')+'</button>'
    +'</div>';

  var budget='<div class="cc-budget" role="status">'
    +'<span class="risk">风险等级<b>Lv.'+earn+'</b></span><i class="cc-sep"></i>'
    +'<span class="gain">已获得<b>'+earn+'</b></span><i class="cc-sep"></i>'
    +'<span class="spent">已花费<b>'+spend+'</b></span><i class="cc-sep"></i>'
    +'<span class="left">剩余<b>'+left+'</b></span></div>'
    +rgCCRewardLine(earn);

  var foot='<div class="cc-foot">'
    +'<div class="cc-sum">已选<b>'+nOn+'</b>条 · 获得<b class="gain">'+earn
    +'</b>· 花费<b class="spent">'+spend+'</b>· 剩余<b>'+left+'</b></div>'
    +'<button type="button" class="cc-clear" data-rgact="ccclear">清空</button>'
    +'<button type="button" class="btn primary" data-rgact="ccdone"'
    +(prob?(' disabled title="'+esc(prob)+'"'):'')+'>确认合约</button></div>';

  var oldBody=host.querySelector('.cc-body');
  var oldGrid=host.querySelector('.cc-grid');
  var scroll=oldGrid&&oldGrid.dataset.tab===tab?oldBody.scrollTop:0;
  host.innerHTML='<div class="rg-modal rg2-modal" data-rgclose="1">'
    +'<div class="rg-modal-card cc-card-shell" role="dialog" aria-label="选择危机合约">'
    +'<div class="rg-modal-head"><b>选择危机合约</b>'
    +'<button type="button" class="rg-modal-x" data-rgact="closemodal" aria-label="关闭">✕</button></div>'
    +'<div class="cc-controls"><p class="cc-intro">左边 debuff 给你合约点（也是风险等级），右边 buff 花合约点；剩余点数不返还、不换钱，只在徽章上展示。开局后本局不能更换。</p>'
    +budget+tabs+'</div><div class="cc-body">'
    +'<div class="cc-grid" data-tab="'+tab+'">'
    +col(cc.debuffs||[],'DEBUFF','debuff','每条给合约点')
    +col(cc.buffs||[],'BUFF','buff','每条花合约点')
    +'</div>'+sp
    +(prob?('<p class="cc-warn" role="alert">'+esc(prob)+'</p>'):'')
    +'</div>'+foot+'</div></div>';
  host.querySelector('.cc-body').scrollTop=scroll;
}

/* ==================================================================
 * 道具商城（ITEM，2026-11-18）：账号层一次性消耗品。积分购买（服务端
 * 扣分 + 库存 +1 同一事务）、局后随机掉落（服务端 seed 判定）、开局最多
 * 携带 1 个（开局成功时服务端扣库存并注入本局效果）。挑战局禁带（入口
 * 锁定 + 服务端 400）。库存/积分/掉落全部以服务端回包为准，前端只渲染。
 * ================================================================== */
var RG_ITEM_CAP=9;                           /* 每种道具库存上限（服务端 meta.cap 同口径） */
function rgItemById(id){
  var arr=RG.items||[];
  for(var i=0;i<arr.length;i++) if(String(arr[i].id)===String(id)) return arr[i];
  return null;
}
function rgItemOwned(id){
  var o=RG.owned||{}; return Number(o[id])||0;
}
function rgItemUntake(silent){
  RG.itemSel='';
  try{ localStorage.setItem('gq-rogue-item',''); }catch(e){}
  if(!silent){ rgPaintModal(); if(RG.st) rgPaint(); else rgPaintHome(); }
}
function rgLoadItems(){
  if(RG.items){
    /* 列表在手：清掉本地选择里的未知 id（数据文件变动后的脏选择） */
    if(RG.itemSel&&!rgItemById(RG.itemSel)) rgItemUntake(true);
    if(RG.modal==='items') rgPaintItems();
    return;
  }
  if(RG.itemsLoading) return;
  RG.itemsLoading=true;
  rgPost('items',{},function(err,d){
    RG.itemsLoading=false;
    if(err||!d||!d.items){ RG.items=[]; RG.owned={}; RG.itemsPts=0; }
    else{ RG.items=d.items||[]; RG.owned=d.owned||{}; RG.itemsPts=Number(d.pts)||0; }
    if(RG.itemSel&&!rgItemById(RG.itemSel)) rgItemUntake(true);
    if(RG.modal==='items') rgPaintItems();
    if(RG.st==null&&S.view==='rogue') rgPaintHome();
  });
}
/* 开局页入口卡（挑战选中时锁定：挑战局禁带道具，服务端也拦） */
function rgItemPickHtml(locked){
  /* 挑战选中 = 本局不带道具（服务端也拒收）。同 CC：只锁展示，不清本地选择。 */
  if(locked){
    return rgSetupCard({
      act:'itempick', icon:'bag', label:'道具', value:'挑战局禁用', decor:'bag',
      desc:'挑战局不能携带道具；先取消挑战再改道具', locked:true,
      lockTip:'挑战局不能携带道具；先取消挑战再改道具', state:'idle'
    });
  }
  var d=RG.itemSel?rgItemById(RG.itemSel):null;
  if(!d){
    return rgSetupCard({
      act:'itempick', icon:'bag', label:'道具', value:'未携带', decor:'bag',
      desc:'积分购买 · 局后有概率掉落；开局最多带 1 个', locked:locked,
      lockTip:'挑战局不能携带道具', state:'idle'
    });
  }
  return rgSetupCard({
    act:'itempick', icon:'bag', label:'道具 · 已携带', value:d.name, decor:'bag',
    desc:d.desc||'', tip:d.desc||'', locked:locked,
    lockTip:'挑战局不能携带道具；先取消挑战再改道具',
    state:locked?'idle':'done'
  });
}

/* 局内左栏携带道具徽章 */
function rgItemBadge(item){
  if(!item||!item.id) return '';
  return '<div class="rg2-deckbadge rg2-itembadge" style="--dc:#F2B544" title="'
    +esc('携带道具 · '+(item.desc||item.name))+'">'
    +'<i aria-hidden="true"></i><span>'
    +esc((item.icon?item.icon+' ':'')+'道具 · '+(item.name||item.id))+'</span></div>';
}
/* 本局规则（2026-11-19 用户要求）：局内展示已启动的牌组/赌注/挑战/合约/道具
   具体词条。inline = 左轨详情里的紧凑版；full = 弹层完整版（带说明与合约条目）。 */
function rgGoalText(g){
  g=g||{};
  var t=String(g.type||'');
  if(t==='clear3') return '打穿主局（Ante 8 Boss）';
  if(t==='depth') return '撑到第 '+Number(g.n||0)+' 层';
  if(t==='hand_score') return '单次出牌达到 '+Number(g.n||0)+' 分';
  return '';
}
function rgRunConfRows(st){
  var rows=[];
  if(st.deck&&st.deck.name) rows.push(['牌组',(st.deck.icon?st.deck.icon+' ':'')+st.deck.name,st.deck.desc||'']);
  if(st.stake&&st.stake.name) rows.push(['赌注',st.stake.name,st.stake.desc||'']);
  if(st.challenge&&st.challenge.name){
    var goal=rgGoalText(st.challenge.goal);
    rows.push(['挑战',(st.challenge.icon?st.challenge.icon+' ':'')+st.challenge.name,
      (st.challenge.desc||'')+(goal?'（目标：'+goal+'）':'')]);
  }
  if(st.cc){
    var bits=[];
    (st.cc.debuffs||[]).forEach(function(d){ bits.push((d.icon?d.icon+' ':'')+(d.name||d.id)+' +'+(Number(d.points)||0)); });
    (st.cc.buffs||[]).forEach(function(d){ bits.push((d.icon?d.icon+' ':'')+(d.name||d.id)+' -'+(Number(d.cost)||0)); });
    var sp=st.cc.specialty?(TYPE_CN[st.cc.specialty]||st.cc.specialty):'';
    rows.push(['危机合约','Lv.'+(Number(st.cc.risk)||0)+(sp?' · 专精'+sp:''),
      bits.join(' · ')||'（无条目）']);
  }
  if(st.item&&st.item.id) rows.push(['道具',(st.item.icon?st.item.icon+' ':'')+st.item.name,st.item.desc||'']);
  if(st.pure) rows.push(['纯净','纯净局','白赌注 + 无挑战 + 无合约 + 无道具']);
  return rows;
}
function rgRunConfHtml(st){
  var rows=rgRunConfRows(st);
  /* 2026-11-19：左轨这块做成可折叠 <details>，收起时 summary 仍带关键配置摘要；
     展开状态存 RG.runConfOpen，牌桌每次重绘不丢。 */
  var brief=rows.map(function(r){
    if(r[0]==='危机合约'&&st.cc) return '合约 Lv.'+(Number(st.cc.risk)||0);
    return String(r[1]).replace(/^\S+\s+/,'');
  }).join(' · ');
  return '<details class="rg2-runconf" data-rgrunconf="1"'+(RG.runConfOpen?' open':'')+'>'
    +'<summary><span>本局规则</span><em>'+esc(brief)+'</em></summary>'
    +'<div class="rg2-runconf-body">'
    +rows.map(function(r){
        return '<div class="rg2-conf-row"><small>'+esc(r[0])+'</small>'
          +'<b>'+esc(r[1])+'</b><em>'+esc(r[2])+'</em></div>';
      }).join('')
    +'</div></details>';
}
/* 弹层用：逐条列出危机合约 debuff/buff 的说明（inline 左轨只放名称+点数） */
function rgRunConfCcDetail(st){
  var cc=st&&st.cc;
  if(!cc) return '';
  var items=(cc.debuffs||[]).map(function(d){return {d:d,kind:'debuff'};})
    .concat((cc.buffs||[]).map(function(d){return {d:d,kind:'buff'};}));
  if(!items.length) return '';
  return '<div class="rg2-runconf full"><h5>危机合约条目</h5>'
    +items.map(function(x){
        var d=x.d, tag=x.kind==='debuff'?('+'+Number(d.points||0)+' 点'):('-'+Number(d.cost||0)+' 点');
        return '<div class="rg2-conf-row"><small>'+tag+'</small>'
          +'<div><b>'+esc((d.icon?d.icon+' ':'')+(d.name||d.id))+'</b>'
          +'<em>'+esc(d.desc||'')+'</em></div></div>';
      }).join('')
    +'</div>';
}
function rgPaintRunConf(){
  var host=$('rgModalHost'); if(!host||!RG.st) return;
  var rows=rgRunConfRows(RG.st);
  var body='<div class="rg2-runconf full">'
    +rows.map(function(r){
        return '<div class="rg2-conf-row"><small>'+esc(r[0])+'</small>'
          +'<div><b>'+esc(r[1])+'</b><em>'+esc(r[2])+'</em></div></div>';
      }).join('')
    +'</div>'
    +rgRunConfCcDetail(RG.st)
    +'<p class="hint">赌注为累积生效：当前档及以下全部赌注词条都会生效；危机合约为开局锁定，本局不可更改。</p>';
  host.innerHTML=rgModalShell('本局规则',body);
}
function rgItemRarityTag(r){
  var map={common:['普通','#5BB0E6'],uncommon:['优良','#9B8CFA']};
  var it=map[String(r||'common')]||map.common;
  return '<i class="rg2-itemrar" style="color:'+it[1]+'" aria-hidden="true">'+it[0]+'</i>';
}
/* 商城弹层：顶部积分条 + 道具卡列表；购买按钮带禁用原因与 loading 态
   （请求中禁用防连点重复扣分），携带/取消携带即改本地选择并回开局页。 */
function rgPaintItems(){
  var host=$('rgModalHost'); if(!host) return;
  if(!RG.items){
    host.innerHTML=rgModalShell('道具商城',
      '<p class="hint">'+(RG.itemsLoading?'商城加载中…':'商城暂时不可用，稍后再试')+'</p>');
    return;
  }
  var sel=String(RG.itemSel||'');
  var cards=(RG.items||[]).map(function(d){
    var own=rgItemOwned(d.id), price=Number(d.price)||0;
    var carried=sel===String(d.id);
    var full=own>=RG_ITEM_CAP, poor=RG.itemsPts<price;
    var busy=RG.itemBusy===String(d.id);
    var why=busy?'购买中…':(full?'库存已满':(poor?('积分还差 '+(price-RG.itemsPts)+' 分'):''));
    return '<div class="rg2-itemcard'+(carried?' sel':'')+'" style="--dc:#F2B544">'
      +'<b>'+esc((d.icon?d.icon+' ':'')+d.name)+rgItemRarityTag(d.rarity)
      +'<i class="rg2-ccpts">$'+price+'</i></b>'
      +'<span>'+esc(d.desc||'')+'</span>'
      +'<em>'+(d.droppable?'可掉落 · ':'仅商城 · ')+'库存 '+own+' / '+RG_ITEM_CAP
      +(carried?' · 本局携带':'')+'</em>'
      +'<div class="rg2-itemops">'
      +'<button type="button" class="btn'+((poor||full||busy)?'':' primary')
      +'" data-rgact="itembuy" data-rgarg="'+esc(d.id)+'"'
      +((poor||full)?(' disabled title="'+esc(why)+'"'):'')
      +(busy?' aria-busy="true" disabled':'')
      +'>'+(busy?'购买中…':((poor||full)?why:('购买 $'+price)))+'</button>'
      +(carried
        ?'<button type="button" class="btn ghost" data-rgact="itemuntake">取消携带</button>'
        :'<button type="button" class="btn" data-rgact="itemtake" data-rgarg="'+esc(d.id)+'">携带</button>')
      +'</div></div>';
  }).join('');
  var cd=sel?rgItemById(sel):null;
  host.innerHTML=rgModalShell('道具商城',
    '<div class="rg2-deckintro">用积分买一次性道具，开局前最多携带 1 个；普通局打完有概率掉落（打穿主局掉率更高），认输不掉。购买与携带立即生效，库存与积分以服务端为准。</div>'
    +'<div class="rg2-ccbudget" role="status"><span>积分 <b>'+RG.itemsPts+'</b></span>'
    +'<span>携带 <b>'+(cd?esc((cd.icon?cd.icon+' ':'')+cd.name):'未携带')+'</b></span></div>'
    +'<div class="rg2-itemgrid">'+cards+'</div>');
}
function rgItemBuy(id){
  id=String(id||'');
  if(!id||RG.itemBusy) return;
  var d=rgItemById(id);
  if(!d) return;
  var price=Number(d.price)||0;
  if(rgItemOwned(id)>=RG_ITEM_CAP||RG.itemsPts<price) return;   /* 按钮本已禁用，防御 */
  RG.itemBusy=id;
  rgPaintItems();                              /* 按钮进 loading/禁用态，防连点 */
  rgPost('items/buy',{id:id},function(err,d2){
    RG.itemBusy=null;
    if(err){ rgMsg(String(err.error||err),true); rgPaintItems(); return; }
    if(d2){ RG.owned=d2.owned||RG.owned; RG.itemsPts=Number(d2.pts)||RG.itemsPts; }
    rgMsg('');
    toast('已购买「'+esc(d.name)+'」×1，库存 '+rgItemOwned(id)+' / '+RG_ITEM_CAP);
    rgPaintItems();
  });
}

/* ---------- v4 §6 首通奖励状态（RW）：懒加载一次 + chips 渲染 ----------
   POST /api/rogue/rewards（需通行证身份；匿名 403 = 未登录态静默降级）。
   未登录：全部按未领取显示但不显示具体积分（chip 只写「首通可领」）。
   已登录：claimed 查 key（stake:<num> / challenge:<id> / cc:<lv> / deck:<id>），
   repeat_pts 是公开数据（不涉个人），未登录也照常显示。 */
function rgLoadRewards(){
  if(RG.rewardsDone||RG.rewardsLoading) return;
  if(LIVE&&!(S.PASS&&S.PASS.id)){
    /* 进视图时 passBoot 可能还没回来：最多重试 3 次，pass 就绪后自动补
       （rgPrefetchDex 同款节奏）；3 次后还没有通行证 = 匿名浏览，落未登录态
       （chips 显示「首通可领」不给具体积分），不再无限重试。 */
    if(RG.rewardsTries<3&&!RG.rewardsWait){
      RG.rewardsWait=true;
      setTimeout(function(){
        RG.rewardsWait=false; RG.rewardsTries++;
        if(S.view==='rogue'){ rgLoadRewards(); if(!RG.token&&!RG.modal) rgPaintHome(); }
      }, 600);
      return;
    }
    RG.rewardsDone=true; RG.rewardsAnon=true;
    RG.rewardsClaimed={}; RG.rewardsProgress=null;
    return;
  }
  RG.rewardsLoading=true;
  rgPost('rewards',{},function(err,d){
    RG.rewardsLoading=false;
    RG.rewardsDone=true;
    if(err||!d||!(d.claimed&&typeof d.claimed==='object')){
      RG.rewardsClaimed={}; RG.rewardsProgress=null; RG.rewardsAnon=true;
    } else {
      RG.rewardsClaimed=d.claimed;
      RG.rewardsProgress=(d.progress&&typeof d.progress==='object')?d.progress:null;
      RG.rewardsAnon=false;
    }
    if(!RG.token&&!RG.modal&&S.view==='rogue') rgPaintHome();
    else if(RG.modal&&(RG.modal==='stakes'||RG.modal==='challenges'
                      ||RG.modal==='decks'||RG.modal==='cc'))
      rgPaintModal();                            /* 弹层开着也要补 chips（数据后到） */
  });
}
/* 终局回开局页：本局可能新领了首通，缓存作废重拉（force）。 */
function rgRefreshRewards(){
  RG.rewardsDone=false; RG.rewardsClaimed=null; RG.rewardsProgress=null; RG.rewardsAnon=false;
  rgLoadRewards();
}
function rgClaimed(key){
  return !!(RG.rewardsClaimed&&RG.rewardsClaimed[key]);
}
/* 首通 chip：key 形如 stake:3 / challenge:burst_off / cc:5 / deck:ghost；
   pts<=0（白赌注 / 金彩虹挑战取消首通）不出 chip。 */
function rgFirstChip(key,pts){
  var n=Number(pts)||0;
  if(n<=0||!RG.rewardsDone) return '';
  if(RG.rewardsAnon) return '<span class="rg2-claimchip">首通可领</span>';
  if(rgClaimed(key)) return '<span class="rg2-claimchip done">首通已领 ✓</span>';
  return '<span class="rg2-claimchip gold">首通 +'+n+'</span>';
}
/* 重复通关津贴 chip：公开数据，未登录也显示。 */
function rgRepeatChip(pts){
  var n=Number(pts)||0;
  if(n<=0) return '';
  return '<span class="rg2-claimchip repeat">每次通关 +'+n+'</span>';
}
/* 挑战五档难度色标（v4 §3；颜色与全站铭牌四档同源）。 */
var RG_TIER_CN={normal:'普通',bronze:'铜',silver:'银',gold:'金',rainbow:'彩虹'};
function rgTierChip(tier){
  var t=String(tier||'');
  if(!RG_TIER_CN[t]) t='normal';
  return '<span class="rg2-tierchip t-'+t+'">'+RG_TIER_CN[t]+'</span>';
}

/* 开局页（B.3.6）：标题 + 一句话玩法 + 折叠规则 + 开局按钮 */
/* P7-6 开局页门槛提示：均来自 dex 回包 me（owned/need/gate/poolN），
   不新增接口；不足 40 张时给「去图鉴抽卡」入口（data-go=gacha 全局接管）。 */
function rgGateHtml(me){
  if(!me||typeof me.owned!=='number') return '';
  var need=Number(me.need)||0;
  if(!need) return '';
  var gap=Math.max(0,need-me.owned);
  /* 达标后不再显示「79 / 40」这种超额分母，直接写实数张数 */
  var s='<div class="rg2-metric"><small>表情包收藏</small><b>'
    +me.owned+(gap>0?(' / '+need):' 张')+'</b><em>';
  if(gap>0){
    s+='还差 '+gap+' 张';
    if(me.gate) s+=' <button type="button" class="rg2-link" data-go="gacha">去抽卡</button>';
    else s+='（门槛已关）';
  } else {
    s+='已达标';
    if(me.poolN!=null) s+=' · 小丑池 '+me.poolN+' 张';
  }
  return s+'</em></div>';
}
/* 玩法说明：从常驻 details 收成「速查卡右上角 ? 按钮」按需展开（2026-11-18 P1-F） */
function rgRulesPanelHtml(){
  return '<div class="rg2-rulespanel"><ol>'
    +'<li>每手出 1～5 张，牌型越大伤害越高（数值见上方速查）</li>'
    +'<li>基础每关 4 手出牌 + 3 次弃牌，牌组会改；弃牌一次扔 1～5 张换新牌</li>'
    +'<li>过关奖励 $3/$4/$5 + 剩手每手 $1，利息每 $5 得 $1（单关上限 $5）；重掷 $5 起每次 +$1</li>'
    +'<li>商店里买小丑（默认 5 槽，负片小丑可扩容）或消耗品（星球升牌型 / 塔罗改手牌 / 幻灵赌一把，最多 2 槽）；$4 补充包开 3 选 1；打穿 8 关后进入无尽模式（Ante 9 起、每 8 章一个终局 Boss），基数 ×2.5</li>'
    +'<li>花色摸鱼♠ / 电动♥ / 复读♣ / 下班♦ 只影响个别小丑的触发条件，牌面本身没区别</li>'
    +'</ol>'
    +'<p class="rg2-rulescredit">本玩法机制致敬《Balatro》（LocalThunk / Playstack）——代码、美术与卡牌文案均为本站原创，非官方作品。</p>'
    +'</div>';
}
function rgPaintHome(){
  /* 挑战选中时锁定牌组/难度入口（挑战数据自带才锁；列表未到 = 不锁，加载完重绘） */
  var chd=rgChallengeById(RG.challengeSel);
  h_set('<div class="tbl rg-tbl rg2-tbl rg-home rg2-home">'
    +'<div class="rg2-homegrid"><div class="rg2-homeleft">'
    +'<div class="rg2-homehead"><div class="rg2-poster">ROGUE RUN</div>'
    +'<h3>肉鸽牌局</h3>'
    +'<p class="rg2-lede">凑牌型打伤害，过盲注进商店买小丑；打穿 8 关（Ante 8 终局 Boss）后进入无尽模式。牌组、赌注难度与挑战可在开局前更换，参数写在入口上。</p></div>'
    +'<div class="rg2-start">'+rgChallengePickHtml()
    +rgDeckPickHtml(!!(chd&&chd.deck))
    +rgStakePickHtml(!!(chd&&chd.stake))
    +rgCCPickHtml(!!chd)
    +rgItemPickHtml(!!chd)
    +'<div class="rg2-homebtns"><button type="button" class="btn primary" data-rgact="new">开局 →</button>'
    +'</div></div></div><div class="rg2-homeright">'
    +'<div class="rg2-typeswrap">'
    +'<details class="rg2-types" open><summary>牌型速查 · 筹码 × 倍率</summary>'
    +'<div class="rg2-typehead"><span>牌型</span><span>筹码</span><span>倍率</span></div>'
    +rgTypeGridHtml()
    +'<p class="rg2-typeformula"><code>伤害 =（牌型筹码 + 牌面筹码）× 倍率</code>'
    +'<span>牌面 2–10 取面值，J/Q/K 记 10，A 记 11</span></p></details>'
    +'<button type="button" class="rg2-types-q" data-rgact="rules" aria-expanded="'+(RG.rulesOpen?'true':'false')+'">? 玩法说明</button>'
    +'</div>'
    +(RG.rulesOpen?rgRulesPanelHtml():'')
    +'<ul class="rg2-quicktips">'
    +'<li><svg class="ico ico--sm" aria-hidden="true" focusable="false"><use href="#icon-cards"/></svg>'
    +'<span>每关 4 手出牌 + 3 次弃牌，打完进商店</span></li>'
    +'<li><svg class="ico ico--sm" aria-hidden="true" focusable="false"><use href="#icon-gem"/></svg>'
    +'<span>过关奖励 $3/$4/$5 + 剩手每手 $1，利息每 $5 得 $1</span></li>'
    +'<li><svg class="ico ico--sm" aria-hidden="true" focusable="false"><use href="#icon-steps"/></svg>'
    +'<span>商店买小丑（默认 5 槽）、消耗品（最多 2 槽）或 $4 补充包</span></li>'
    +'<li><svg class="ico ico--sm" aria-hidden="true" focusable="false"><use href="#icon-stamp"/></svg>'
    +'<span>打穿 8 关（Ante 8 终局 Boss）后进入无尽模式</span></li>'
    +'<li><svg class="ico ico--sm" aria-hidden="true" focusable="false"><use href="#icon-sparkle"/></svg>'
    +'<span>危机合约：选 debuff 换合约点，风险等级越高收益越大</span></li>'
    +'</ul>'
    +rgHomeProgressHtml()
    +'<div class="lb rg2-lb"><div class="lb-head"><b>肉鸽排行榜</b><span>前 8 名</span></div>'
    +'<div class="rg2-lbtabs" role="tablist" aria-label="肉鸽排行榜">'
    +'<button type="button" class="rg2-lbtab'+(RG.lbTab==='depth'?' on':'')+'" data-rglbtab="depth" role="tab" aria-selected="'+(RG.lbTab==='depth')+'">最深抵达</button>'
    +'<button type="button" class="rg2-lbtab'+(RG.lbTab==='hand'?' on':'')+'" data-rglbtab="hand" role="tab" aria-selected="'+(RG.lbTab==='hand')+'">最高伤害</button>'
    +'<button type="button" class="rg2-lbtab'+(RG.lbTab==='cc'?' on':'')+'" data-rglbtab="cc" role="tab" aria-selected="'+(RG.lbTab==='cc')+'">危机合约</button>'
    +'<button type="button" class="rg2-lbtab'+(RG.lbTab==='stake'?' on':'')+'" data-rglbtab="stake" role="tab" aria-selected="'+(RG.lbTab==='stake')+'">赌注</button>'
    +'<button type="button" class="rg2-lbtab'+(RG.lbTab==='chal'?' on':'')+'" data-rglbtab="chal" role="tab" aria-selected="'+(RG.lbTab==='chal')+'">挑战</button></div>'
    +'<div id="rgLbRows"><div class="hint">榜单加载中…</div></div></div>'
    +'<button type="button" class="rg2-textbtn rg2-home-dex" data-rgact="dex">收藏图鉴</button>'
    +'<div class="rg2-homemeta" id="rgHomeMeta"></div>'
    +'</div></div></div>');
  var ty=document.querySelector('#rgHost .rg2-types');
  if(ty){
    var saved=null;
    try{ saved=localStorage.getItem('rg2TypesOpen'); }catch(e){}
    ty.open=saved===null?!window.matchMedia('(max-width:767px) and (orientation:portrait)').matches:saved==='1';
    ty.addEventListener('toggle',function(){
      try{ localStorage.setItem('rg2TypesOpen',ty.open?'1':'0'); }catch(e){}
    });
  }
  if(RG.dexData&&RG.dexData.me){
    var host=document.querySelector('#rgHost .rg-home');
    if(host){
      var meta=host.querySelector('#rgHomeMeta')||host, me=RG.dexData.me, cards='';
      /* poster 只留 ROGUE RUN：层数放下面指标卡，避免同一数字上下出现两次 */
      if(me.bestDepth){
        cards+='<div class="rg2-metric"><small>最深抵达</small><b>第 '+me.bestDepth+' 层</b>'
          +'<em>已收藏 '+(RG.dexData.dex||[]).length+' / '+(RG.dexData.all||[]).length+'</em></div>';
      }
      if(me.bestHand){
        var bhl=me.bestHandHl;
        cards+='<div class="rg2-metric"><small>最高一手</small><b>'+rgBig(me.bestHand)+' 分</b>'
          +'<em>'+(bhl?(esc(TYPE_CN[bhl.handType]||bhl.handType||'')
            +' <button type="button" class="rg2-link" data-rgmyhl="1">看构筑</button>'):'旧记录')+'</em></div>';
      }
      var gh=rgGateHtml(me);
      if(gh) cards+=gh;
      if(cards) meta.innerHTML='<div class="rg2-metrics">'+cards+'</div>';
    }
  }
  rgLoadLb();
  rgLoadDecks();
  rgLoadStakes();
  rgLoadChallenges();
  rgLoadCC();
  rgLoadItems();
  rgLoadRewards();
}
/* v4 §6 首页首通进度：`首通 12/26 · 还剩 14 项`（progress got/total/left 全部
   服务端动态下发，前端不写死池子大小）；未登录显示「登录后可领首通」不给数字。 */
function rgHomeProgressHtml(){
  if(!RG.rewardsDone) return '';
  if(RG.rewardsAnon||!RG.rewardsProgress)
    return '<div class="rg2-homeprog" role="status"><span>登录后可领首通</span>'
      +'<em>赌注 / 挑战 / 合约首通积分在这里记进度</em></div>';
  var p=RG.rewardsProgress;
  return '<div class="rg2-homeprog" role="status"><span>首通 <b>'
    +(Number(p.got)||0)+' / '+(Number(p.total)||0)+'</b> · 还剩 <b>'
    +(Number(p.left)||0)+'</b> 项</span>'
    +'<em>打穿对应难度即入账，金彩虹挑战与高合约走每次通关津贴</em></div>';
}

/* 肉鸽排行榜：最深抵达 + 单次最高伤害（2026-11-15 用户拍板）。
   两榜都只在开局页加载一次并缓存，切换 tab 不重复请求；最高伤害行可
   点开「精彩一手」构筑快照。 */
function rgBig(n){
  n=Number(n)||0;
  if(n<10000) return String(n);
  var units=[[1e24,'秭'],[1e20,'垓'],[1e16,'京'],[1e12,'万亿'],[1e8,'亿'],[1e4,'万']];
  for(var i=0;i<units.length;i++){
    if(n>=units[i][0]){
      var v=n/units[i][0];
      var s=v>=100?v.toFixed(0):(v>=10?v.toFixed(1):v.toFixed(2));
      return s.replace(/\.0+$/,'').replace(/(\.\d)0$/,'$1')+units[i][1];
    }
  }
  return String(n);
}
/* 大数科学计数：比分段单位更适合「一眼看出量级」（1.25×10^15）。 */
function rgSci(n){
  n=Number(n)||0;
  if(n<1e8) return '';
  var e=Math.floor(Math.log10(n));
  var m=n/Math.pow(10,e);
  return m.toFixed(2).replace(/\.0+$/,'').replace(/(\.\d)0$/,'$1')+'×10^'+e;
}
/* 精彩一手的「本局配置」摘要：赌注 / 合约 / 挑战 / 道具 / 纯净（2026-11-19） */
function rgHlContext(hl){
  if(!hl) return [];
  var a=[];
  var st=hl.stake||null;
  if(st&&Number(st.num)>0) a.push(st.name||(st.short+'赌注'));
  if(hl.cc&&Number(hl.cc.risk)>0) a.push('合约 Lv.'+Number(hl.cc.risk));
  if(hl.challenge&&hl.challenge.name) a.push('挑战·'+hl.challenge.name);
  if(hl.item&&hl.item.name) a.push((hl.item.icon?hl.item.icon+' ':'')+hl.item.name);
  if(hl.pure) a.push('纯净');
  return a;
}
/* 红/绿/黑…赌注短名（与 rogue_core.RW_STAKE_CN 同序） */
var RG_STAKE_CN=['白','红','绿','黑','蓝','紫','橙','金'];
function rgStakeCnByNum(n){
  n=Number(n)||0;
  return RG_STAKE_CN[n]||('第'+n+'档');
}
function rgLbRowsHtml(kind,rows){
  if(!rows||!rows.length) return '<div class="empty">还没有数据，等着被写上第一批。</div>';
  if(kind==='hand'){
    return rows.map(function(x,i){
      var hl=x.hl||null;
      var typ=hl?(TYPE_CN[hl.handType]||hl.handType||''):'';
      var deck=hl&&hl.deck?(hl.deck.name||''):'';
      var ext=rgHlContext(hl);
      var meta=hl?([typ,deck].filter(Boolean).concat(ext).join(' · ')):'旧记录 · 没有构筑快照';
      return '<button type="button" class="lb-row rg2-hlrow"'
        +(hl?' data-rghl="'+i+'"':' disabled')+'>'
        +'<span class="lb-rank">'+(i<9?'0'+(i+1):(i+1))+'</span>'
        +'<span class="lb-name">'+esc(x.name||'群友')+'</span>'
        +'<span class="rg2-hlmeta">'+esc(meta)+'</span>'
        +'<span class="lb-ms" title="'+esc(String(x.score))+'">'+rgBig(x.score)+'<small>分</small></span></button>';
    }).join('');
  }
  if(kind==='cc'||kind==='stake'||kind==='chal'){
    var mx=0;
    rows.forEach(function(x){
      var v=kind==='cc'?Number(x.risk):(kind==='stake'?Number(x.stake):Number(x.done));
      if(v>mx) mx=v;
    });
    mx=Math.max(1,mx);
    return rows.map(function(x,i){
      var v=kind==='cc'?Number(x.risk)||0:(kind==='stake'?Number(x.stake)||0:Number(x.done)||0);
      var w=Math.max(8,Math.round(v*100/mx));
      var main=kind==='cc'?('Lv.'+v):(kind==='stake'?(rgStakeCnByNum(v)+'赌注'):(v+' 个'));
      var sub=kind==='chal'?'已完成挑战':('最深第 '+(Number(x.depth)||0)+' 层');
      return '<div class="lb-row"><span class="lb-rank">'+(i<9?'0'+(i+1):(i+1))+'</span>'
        +'<span class="lb-name">'+esc(x.name||'群友')+'<em class="rg2-lbsub">'+esc(sub)+'</em></span>'
        +'<span class="lb-track"><span class="lb-bar" style="width:'+w+'%"></span></span>'
        +'<span class="lb-ms">'+esc(main)+'</span></div>';
    }).join('');
  }
  var top=Math.max(1,Number(rows[0].depth)||1);
  return rows.map(function(x,i){
    var d=Number(x.depth)||0;
    var w=Math.max(8,Math.round(d*100/top));
    return '<div class="lb-row"><span class="lb-rank">'+(i<9?'0'+(i+1):(i+1))+'</span>'
      +'<span class="lb-name">'+esc(x.name||'群友')+'</span>'
      +'<span class="lb-track"><span class="lb-bar" style="width:'+w+'%"></span></span>'
      +'<span class="lb-ms">'+d+'<small>层</small></span></div>';
  }).join('');
}
function rgLbRender(){
  var el=$('rgLbRows'); if(!el) return;
  var kind=RG.lbTab||'depth';
  if(!RG.lbCache[kind]){ el.innerHTML='<div class="hint">榜单加载中…</div>'; return; }
  var rows=RG.lbCache[kind];
  /* 标题跟真实行数走：只有一条时不再挂「前 8 名」 */
  var hd=document.querySelector('#rgHost .rg2-lb .lb-head span');
  if(hd) hd.textContent=rows.length?('前 '+Math.min(8,rows.length)+' 名'):'暂无记录';
  el.innerHTML=rgLbRowsHtml(kind,rows);
}
function rgLoadLb(){
  var kind=RG.lbTab||'depth', el=$('rgLbRows');
  if(RG.lbCache[kind]){ rgLbRender(); return; }
  if(el) el.innerHTML='<div class="hint">榜单加载中…</div>';
  var board=({hand:'rogue_hand',cc:'rogue_cc',stake:'rogue_stake',
              chal:'rogue_chal'})[kind]||'rogue';
  fetch('/api/leaderboard?board='+board).then(function(r){ return gjson(r); })
    .then(function(d){
      RG.lbCache[kind]=d.rows||[];
      if(RG.lbTab===kind) rgLbRender();
    }).catch(function(){
      if(RG.lbTab===kind&&el) el.innerHTML='<div class="hint">榜单加载失败</div>';
    });
}
function rgSetLbTab(kind){
  var ok={depth:1,hand:1,cc:1,stake:1,chal:1};
  RG.lbTab=ok[kind]?kind:'depth';
  var tabs=document.querySelectorAll('#rgHost [data-rglbtab]');
  for(var i=0;i<tabs.length;i++){
    var on=tabs[i].getAttribute('data-rglbtab')===RG.lbTab;
    tabs[i].classList.toggle('on',on);
    tabs[i].setAttribute('aria-selected',on?'true':'false');
  }
  rgLoadLb();
}
function rgHlOpen(row){
  if(!row||!row.hl) return;
  RG.hlRow=row; RG.modal='hl'; rgPaintModal();
}
function rgHlEventName(ev,hl){
  var kind=ev&&ev.kind;
  if(kind==='hand') return '牌型基础';
  if(kind==='card') return '第 '+((Number(ev.ref)||0)+1)+' 张';
  if(kind==='joker'){
    var j=(hl.jokers||[])[Number(ev.ref)];
    return j?('小丑 · '+(j.name||j.id)):'小丑';
  }
  if(kind==='held') return '手持牌';
  return kind||'计分';
}
function rgHlEventFx(ev){
  var a=[];
  if(ev&&ev.chips) a.push('+'+ev.chips+' 筹码');
  if(ev&&ev.mult) a.push('+'+ev.mult+' 倍率');
  if(ev&&ev.xmult) a.push('×'+ev.xmult);
  if(ev&&ev.money) a.push('+$'+ev.money);
  if(!a.length&&ev&&ev.after&&ev.after.score!=null) a.push('→ '+rgBig(ev.after.score)+' 分');
  return a.join(' · ');
}
function rgPaintHl(){
  var host=$('rgModalHost'); if(!host) return;
  var row=RG.hlRow||{}, hl=row.hl||{};
  if(!hl){
    host.innerHTML=rgModalShell('精彩一手','<p class="hint">这局没有保存构筑快照。</p>');
    return;
  }
  var htype=TYPE_CN[hl.handType]||hl.handType||'';
  var deck=hl.deck||{}, lv=hl.level||{};
  /* 2026-11-19：卡牌/小丑可点开详情（牌面/增强/版本/蜡封/成长计数） */
  var cards=(hl.cards||[]).map(function(c,i){
    return rgCardHtml(c,'rg2-hlcard',' data-rghlcard="'+i+'" title="点开看牌面详情"');
  }).join('');
  var jokers=(hl.jokers||[]).map(function(j,i){
    var img=j.sticker?('<img src="'+rgSticker(j)+'" alt="" width="44" height="44">')
      :'<span class="rg2-hlnoimg" aria-hidden="true">'+esc((j.name||'?').charAt(0))+'</span>';
    return '<button type="button" class="rg2-hljoker" data-rghljoker="'+i+'" title="点开看小丑详情">'
      +img+'<b>'+esc(j.name||j.id)+'</b>'
      +(j.ed?('<span class="rg2-jed rg2-jed-'+esc(j.ed)+'">'+esc(rgEDefName('editions',j.ed))+'</span>'):'')
      +'</button>';
  }).join('');
  var ctxParts=rgHlContext(hl);
  var ctxChips=ctxParts.length
    ?('<div class="rg2-hlctx">'+ctxParts.map(function(s){
       return '<span class="rg2-hlchip">'+esc(s)+'</span>';}).join('')+'</div>')
    :'';
  /* v4：计分流水先聚合（连续相同三元组并成一条，如 held ×1.5 ×176）再截断，
     上百条的 Baron/Mime 流水不再整屏重复。 */
  var aggAll=rgAggBreakdown(hl.breakdown);
  var br=aggAll.slice(0,20).map(function(g){
    var ev=g.ev||g;
    return '<div class="rg2-hlbr"><span>'+esc(rgHlEventName(ev,hl))+'</span><b>'
      +esc(rgHlEventFx(ev)+(g.n>1?(' ×'+g.n):''))+'</b></div>';
  }).join('');
  var brMore=aggAll.length>20?'<div class="rg2-hlmore">…流水已截断（'
    +aggAll.length+' 条合并后）</div>':'';
  var ctx='第 '+esc(String(hl.ante||1))+' 章 · '+esc(BLIND_CN[Number(hl.blindNo)||0]||'盲注');
  var body='<div class="rg2-hlhead">'
    +'<div class="rg2-hlstat"><small>单次出牌</small><b title="'+esc(String(hl.score))+'">'+rgBig(hl.score)+'<i>分</i></b></div>'
    +'<div class="rg2-hlstat"><small>牌型</small><b>'+esc(htype||'—')+'</b></div>'
    +'<div class="rg2-hlstat"><small>牌组</small><b>'+esc(deck.name||'普通牌组')+'</b></div>'
    +'<div class="rg2-hlstat"><small>进度</small><b>'+ctx+'</b></div>'
    +'</div>'
    +ctxChips
    +'<div class="rg2-hlsec"><h4>打出这手 <small class="rg2-hlhint">点牌看详情</small></h4><div class="rg2-hlcards">'+(cards||'<span class="hint">无出牌快照</span>')+'</div></div>'
    +'<div class="rg2-hlsec"><h4>构筑</h4><div class="rg2-hljokers">'+(jokers||'<span class="hint">没有小丑</span>')+'</div></div>'
    +'<div class="rg2-hlsec"><h4>牌型等级</h4><p class="rg2-hllv">L'+esc(String(lv.num||1))+' · '
    +esc(String(lv.chips||0))+' × '+esc(String(lv.mult||0))+'</p></div>'
    +'<div class="rg2-hlsec"><h4>计分流水</h4><div class="rg2-hlbreak">'+(br||'<span class="hint">没有保存流水</span>')+'</div>'+brMore+'</div>'
    +'<div class="rg2-hlfoot"><button type="button" class="btn primary" data-rgact="copyhl">复制打法</button></div>';
  host.innerHTML=rgModalShell('精彩一手 · '+esc(row.name||'群友'),body);
}
/* 卡牌/小丑详情浮层（2026-11-19 用户拍板：榜单构筑可点开看详情）。
   纯展示，读 hl 快照，不请求服务端。 */
var RG_HL_STK={eternal:'永恒（不能卖/不能毁）',perishable:'易逝（5 回合后失效）',
               rental:'租借（每关结束付 $1）'};
function rgHlDetailClose(){
  var el=document.getElementById('rgHlDetail');
  if(el){ el.hidden=true; el.innerHTML=''; }
  RG.hlDetail=null;
}
function rgHlDetailOpen(kind,idx){
  var hl=(RG.hlRow&&RG.hlRow.hl)||null;
  if(!hl) return;
  var title='',rows=[];
  if(kind==='card'){
    var c=(hl.cards||[])[Number(idx)];
    if(!c) return;
    var stone=c.enh==='stone';
    title=(stone?'石头牌':(rgRankTxt(c.r)+rgSuitChar(c.s)))+' · 牌面详情';
    rows.push(['基础筹码',String(stone?50:rgChipVal(c.r))+' 筹码']);
    if(c.enh) rows.push(['增强',rgEDefName('enhancements',c.enh)]);
    if(c.ed) rows.push(['版本',rgEDefName('editions',c.ed)]);
    if(c.seal) rows.push(['蜡封',rgEDefName('seals',c.seal)]);
    rows.push(['花色',stone?'无（石头牌）':(['黑桃','红桃','梅花','方块'][c.s]||'')]);
  }else{
    var j=(hl.jokers||[])[Number(idx)];
    if(!j) return;
    title=(j.name||j.id)+' · 小丑详情';
    if(j.ed) rows.push(['版本',rgEDefName('editions',j.ed)]);
    var stks=(j.stk||[]).map(function(s){return RG_HL_STK[s]||s;});
    if(stks.length) rows.push(['贴纸',stks.join(' / ')]);
    if(j.g&&j.g.length) rows.push(['成长计数',j.g.join(' / ')]);
    rows.push(['效果',j.desc||'旧快照未记录，当前卡池也查不到这张小丑的文案']);
  }
  var body='<div class="rg2-hldtitle">'+esc(title)+'</div>'
    +'<div class="rg2-hldrows">'+rows.map(function(r){
        return '<div class="rg2-hldrow"><small>'+esc(r[0])+'</small><b>'+esc(r[1])+'</b></div>';
      }).join('')+'</div>'
    +'<div class="rg2-hlfoot"><button type="button" class="btn" data-rghldclose="1">关闭</button></div>';
  var el=document.getElementById('rgHlDetail');
  if(!el){ el=document.createElement('div'); el.id='rgHlDetail'; document.body.appendChild(el); }
  el.innerHTML='<div class="rg2-hldback" data-rghldclose="1"></div>'
    +'<div class="rg2-hldpanel" role="dialog" aria-modal="true" aria-label="详情">'+body+'</div>';
  el.hidden=false;
  RG.hlDetail={kind:kind,idx:Number(idx)};
}
function rgCopyHl(){
  var row=RG.hlRow||{}, hl=row.hl||{};
  if(!hl) return;
  var cardTxt=(hl.cards||[]).map(function(c){
    var s=rgRankTxt(c.r)+rgSuitChar(c.s);
    if(c.enh) s+='·'+rgEDefName('enhancements',c.enh);
    if(c.seal) s+='·'+rgEDefName('seals',c.seal);
    if(c.ed) s+='·'+rgEDefName('editions',c.ed);
    return s;
  }).join(' ');
  var jokerTxt=(hl.jokers||[]).map(function(j){
    var s=j.name||j.id;
    if(j.ed) s+='（'+rgEDefName('editions',j.ed)+'）';
    return s;
  }).join(' + ')||'无';
  var lv=hl.level||{}, deck=hl.deck||{};
  var txt='肉鸽牌局 · 单次出牌 '+hl.score+' 分\n'
    +'牌型：'+(TYPE_CN[hl.handType]||hl.handType||'')+' L'+(lv.num||1)+'（'+(lv.chips||0)+'×'+(lv.mult||0)+'）\n'
    +'牌组：'+(deck.name||'普通牌组')+'\n'
    +'手牌：'+cardTxt+'\n'
    +'小丑：'+jokerTxt;
  function done(){ rgMsg('已复制打法'); }
  function fb(){ try{ window.prompt('手动复制：',txt); }catch(e){} }
  if(navigator.clipboard&&navigator.clipboard.writeText)
    navigator.clipboard.writeText(txt).then(done,fb);
  else fb();
}
/* 终局屏「看排行榜」：回肉鸽开局页（那里有最深抵达榜）。本地先把本局
   深度并进缓存的个人纪录，保证首帧就有「最深抵达」；dex 仍 force 重拉，
   补上本局新买的小丑收藏进度。 */
function rgShowHome(){
  var depth=(RG.st&&RG.st.depth)||0;
  if(RG.dexData&&RG.dexData.me)
    RG.dexData.me.bestDepth=Math.max(Number(RG.dexData.me.bestDepth)||0,depth);
  rgClear(); RG.token=null; RG.st=null; RG.shop=null; RG.sel=[];
  RG.played=null; RG.anim=false; RG.modal=null; RG.typeOpen=null;
  RG.useMode=null; RG.pack=null; RG.packSel=[]; RG.packChoose=1; RG.packName=''; RG.consUid=null;
  RG.ccTmp=null;                             /* CC 工作副本随局清空（ccSel 保留） */
  RG.itemBusy=null;                          /* 购买请求随局清空（itemSel 携带选择保留） */
  RG.lbCache={depth:null,hand:null};
  rgPrefetchDex(true);
  rgRefreshRewards();                          /* v4：本局可能新领首通，进度/chips 重拉 */
  rgPaintHome();
}

/* ==================================================================
 * 弹层三件套（P6-2 牌型面板 / P6-4 牌组矩阵 B 档 / P6-3 收藏图鉴）
 * 统一挂 #rgModalHost（rgPaint 重建 rgHost 时不受影响），backdrop 点击关闭；
 * 手机 390 宽内滚动；触控目标 ≥44px；无 hover 依赖。
 * ================================================================== */
function rgModalShell(title,inner){
  /* v2：PC 宽版卡片（老版 370px 窄卡 + 11px 字被用户点名「太窄、字小」） */
  /* T5-B：弹层头是 sticky + 负 margin-top（盖住卡片圆角），sticky 会被包含块
     下缘夹回，头的「画出来的底边」比其文档流位置低 |margin-top| 像素——首个
     内容行（牌型一览的说明行）实测只剩 -4px，字贴着标题（用户实测「顶着弹层头」）。
     头的 margin-bottom 会被这一夹回吃掉，所以间距用 body 包装层的 padding-top
     给（padding 不参与 margin 折叠，三档断点统一生效）。 */
  return '<div class="rg-modal rg2-modal" data-rgclose="1"><div class="rg-modal-card" role="dialog" aria-label="'+esc(title)+'">'
    +'<div class="rg-modal-head"><b>'+esc(title)+'</b>'
    +'<button type="button" class="rg-modal-x" data-rgact="closemodal" aria-label="关闭">✕</button></div>'
    +'<div class="rg2-mbody" style="padding-top:16px">'+inner+'</div></div></div>';
}
function rgOpenModal(kind){
  RG.modal=(RG.modal===kind)?null:kind;
  if(kind==='types') RG.typeOpen=null;
  rgPaintModal();
}
function rgPaintModal(){
  var host=$('rgModalHost'); if(!host) return;
  if(RG.modal!=='hl') rgHlDetailClose();   /* 离开精彩一手时收起卡牌详情浮层 */
  if(RG.tagReveal){ rgPaintTagReveal(); return; }   /* P7-1 标签获取弹层优先 */
  if(RG.pack&&RG.pack.length){ rgPaintPack(); return; }  /* P7-3 补充包 3 选 1 优先 */
  if(!RG.modal){ host.innerHTML=''; return; }
  if(RG.modal==='runconf') rgPaintRunConf();
  else if(RG.modal==='types') rgPaintTypes();
  else if(RG.modal==='deckmx') rgPaintDeck();
  else if(RG.modal==='dex') rgPaintDex();
  else if(RG.modal==='decks') rgPaintDecks();
  else if(RG.modal==='stakes') rgPaintStakes();
  else if(RG.modal==='challenges') rgPaintChallenges();
  else if(RG.modal==='cc') rgPaintCC();
  else if(RG.modal==='items') rgPaintItems();
  else if(RG.modal==='cons') rgPaintCons();
  else if(RG.modal==='hl') rgPaintHl();
  /* P6.9：数据回包重绘会保留卡片内部 scrollTop，导致「点开就看不到顶部」。
     每次重绘归零 + CSS 把 .rg-modal-head 做 sticky，标题与关闭按钮永远可见。 */
  var card=host.querySelector('.rg-modal-card');
  if(card) card.scrollTop=0;
}

/* P7-3 补充包选牌弹层（买后弹出；PC：Normal/Jumbo 选 1、Mega 选 2）。
   选 1：点卡即选，无二次确认（旧口径）；选 2：点卡多选（再点取消），确认按钮
   统一带走。内容三种形态：消耗品（icon 卡）/ 小丑（贴图卡）/ 扑克牌（牌面卡，
   加入牌组）。关掉弹层不丢包——商店货架会留「待选 · 继续选包」入口。 */
function rgPackItemBody(c){
  if(c.kind==='joker'){
    return '<img src="'+rgSticker(c)+'" alt="" width="48" height="48">'
      +'<b>'+esc(c.name||'')+'</b><span>'+esc(c.desc||'')+'</span>';
  }
  if(c.kind==='card'){
    var cd=c.card||{};
    var sym=rgConsIcon(c);
    var rlab={11:'J',12:'Q',13:'K',14:'A'}[cd.r]||cd.r;
    return '<span class="rg2-pccard'+(cd.s===1||cd.s===3?' red':'')+'" aria-hidden="true">'
      +'<b>'+esc(String(sym))+esc(String(rlab))+'</b></span>'
      +'<b>'+esc(c.name||'')+'</b><span>加入本局牌组（下一关洗入）</span>';
  }
  return '<span class="rg2-cicon big" aria-hidden="true">'+esc(rgConsIcon(c))+'</span>'
    +'<b>'+esc(c.name)+'</b><span>'+esc(c.desc||'')+'</span>';
}
function rgPaintPack(){
  var host=$('rgModalHost'); if(!host) return;
  var items=RG.pack||[];
  var choose=Number(RG.packChoose)||1;
  var pkName=RG.packName||rgPackName(((items[0]||{}).kind)||'');
  var maxN=rgPackItemMax({choose:choose,kind:((items[0]||{}).kind),items:items});
  var sel=(RG.packSel||[]);
  var multi=choose>1;
  var slotClamped=maxN<choose;              /* 槽位把可选数压到低于包 choose（真「槽满」） */
  var cards=items.map(function(c,i){
    var on=sel.indexOf(i)>=0;
    var full=(multi?sel.length>=maxN:on||maxN<1);
    var noMore=(!on&&full)||maxN<1;
    var noMoreTxt=on?null:(maxN<1?'槽满':(slotClamped?'槽满':'选满'));
    return '<button type="button" class="rg2-packcard '+rgConsCls(c)
      +(on?' sel':'')+'" data-rgpack="'+i+'" aria-pressed="'+(on?'true':'false')+'"'
      +' aria-label="选择 '+esc(c.name||'')+'"'
      +(noMore?' disabled':'')+'>'
      +rgPackItemBody(c)
      +'<i>'+(on?(multi?'已选':'选这张'):(noMore?noMoreTxt:(multi?'选/取消':'选这张')))+'</i></button>';
  }).join('');
  var head=pkName+' · '+(choose>1?('最多选 '+Math.max(1,maxN)+' 张'):'选 1');
  var body='<p class="rg-tnote" style="margin:0 0 14px">'
    +(choose>1
      ?'买下的补充包已扣钱：从下面 '+items.length+' 张里最多选 '+Math.max(1,maxN)+' 张（可以少拿，没拿满按跳包计）。'
      :'买下的补充包已扣钱：从下面 '+items.length+' 张里选 1 张带走，其余弃掉。')
    +'</p><div class="rg2-packgrid'+(items.length>4?' wide':'')+'">'+cards+'</div>';
  if(multi){
    body+='<div class="rg2-packskiprow"><button type="button" class="btn primary" data-rgact="packtake"'
      +(sel.length?'':' disabled')+'>带走已选 '+sel.length+' 张</button>'
      +'<button type="button" class="btn ghost" data-rgact="packskip">跳过剩下的 →</button>'
      +'<small>没拿满也按跳包计；若场上有 Red Card，会 +3 倍率</small></div>';
  }else{
    /* P10a Red Card：选 1 界面可跳过这包（不拿卡，计数 +1；槽满也能跳） */
    body+='<div class="rg2-packskiprow"><button type="button" class="btn ghost" data-rgact="packskip">'
      +'跳过这包 →</button><small>不拿卡；若场上有 Red Card，跳过会 +3 倍率</small></div>';
  }
  host.innerHTML=rgModalShell(head, body);
}

/* P7-1 标签获取弹层（Balatro 标签小卡）：图标 + 名 + 一句效果；
   点击任意处关闭，2.8s（reduce 1.2s）自动收起。 */
function rgTagReveal(list){
  RG.tagReveal=list;
  rgPaintModal();
  var paint=list;
  setTimeout(function(){
    if(RG.tagReveal!==paint) return;
    RG.tagReveal=null; rgPaintModal();
  }, rgReduce()?1200:2800);
}
function rgPaintTagReveal(){
  var host=$('rgModalHost'); if(!host) return;
  var cards=(RG.tagReveal||[]).map(function(t){
    return '<div class="rg2-tagcard" data-rgclose="1">'
      +'<div class="rg2-tagicon big" aria-hidden="true">'+esc(rgTagIcon(t))+'</div>'
      +'<b>'+esc(t.name)+'</b><span>'+esc(t.desc||'')+'</span></div>';
  }).join('');
  host.innerHTML='<div class="rg-tagreveal" data-rgclose="1"><div class="rg2-tagreveal-inner" role="status">'
    +'<div class="rg2-kicker">TAG GET · 获得标签</div>'
    +'<div class="rg2-tagcards">'+cards+'</div><small>点击任意处关闭</small></div></div>';
}

/* P6-2 牌型面板：9 行（等级/名/当前筹码×倍率）等级降序；行点开说明+示例牌。
 * T2（2026-11-14 用户反馈）：不显示「打过 x 次」——行内就是等级现值
 * （L 等级 + 当前筹码×倍率），升级在商店做，次数没有信息量。 */
var TYPE_INFO = {
  high_card:{ desc:'不成任何牌型时，取最大的一张计分（同点取最左）。',
    cards:[[9,0],[7,1],[5,2],[3,3],[13,0]], score:[4] },
  pair:{ desc:'两张同点数。「含对子」类小丑在两对/三条/葫芦/四条里也算触发（Balatro 口径）。',
    cards:[[6,0],[6,1],[10,2],[3,3],[2,0]], score:[0,1] },
  two_pair:{ desc:'两个不同点数的对子。只有组成两对的 4 张计分，多出的牌不计面值。',
    cards:[[6,0],[6,1],[10,2],[10,3],[2,0]], score:[0,1,2,3] },
  trips:{ desc:'三张同点数。',
    cards:[[8,0],[8,1],[8,2],[3,3],[2,0]], score:[0,1,2] },
  straight:{ desc:'5 张点数连张。A 可作 14 或 1：10JQKA 与 A2345 都算顺。',
    cards:[[5,0],[6,1],[7,2],[8,3],[9,0]], score:[0,1,2,3,4] },
  flush:{ desc:'5 张同花色。',
    cards:[[5,1],[7,1],[9,1],[11,1],[13,1]], score:[0,1,2,3,4] },
  full_house:{ desc:'三条 + 一对，5 张全计分。',
    cards:[[9,0],[9,1],[9,2],[4,3],[4,0]], score:[0,1,2,3,4] },
  quads:{ desc:'四张同点数。只有这 4 张计分。',
    cards:[[11,0],[11,1],[11,2],[11,3],[2,0]], score:[0,1,2,3] },
  straight_flush:{ desc:'同花又是顺子（含 A2345 低顺同花）。',
    cards:[[5,2],[6,2],[7,2],[8,2],[9,2]], score:[0,1,2,3,4] },
  five_of_a_kind:{ desc:'五张同点数（秘密牌型）。5 张全计分；同花时升级为同花五条。',
    cards:[[9,0],[9,1],[9,2],[9,3],[9,0]], score:[0,1,2,3,4] },
  flush_house:{ desc:'葫芦且五张同花色（秘密牌型）。5 张全计分。',
    cards:[[9,0],[9,0],[9,0],[4,0],[4,0]], score:[0,1,2,3,4] },
  flush_five:{ desc:'五张同点数且同花色（秘密牌型，全表最大）。5 张全计分。',
    cards:[[12,0],[12,0],[12,0],[12,0],[12,0]], score:[0,1,2,3,4] }
};
function rgMiniCard(c,scored){
  return '<span class="rg-mini rg2-mini'+(rgRed(c[1])?' red':'')+(scored?' mscore':'')+'"'
    +' aria-hidden="true"><b>'+rgRankTxt(c[0])+'</b><i>'+rgSuitChar(c[1])+'</i></span>';
}
function rgPaintTypes(){
  var st=RG.st||{};
  var lv=st.handLevels||{};
  var rows=rgTypeOrder().map(function(t){
    var l=lv[t]||{chips:MOCK_BASE[t][0],mult:MOCK_BASE[t][1]};
    var open=RG.typeOpen===t, info=TYPE_INFO[t], n=rgLevelOf(st,t);
    /* 2026-11-15 用户反馈：升过级的牌型行加高亮 + ↑ 标记（颜色之外再给形状线索）。 */
    var h='<div class="rg2-trow'+(open?' open':'')+(n>1?' up':'')+'">'
      +'<button type="button" class="rg2-trowbtn" data-rgtype="'+t+'"'
      +' aria-expanded="'+(open?'true':'false')+'">'
      +'<span class="rg2-tlv">L'+n+(n>1?'<i class="rg2-tup" title="已升级">↑</i>':'')+'</span>'
      +'<b>'+TYPE_CN[t]+'</b>'
      +'<span class="rg2-tval">'+l.chips+' × '+l.mult+'</span></button>';
    if(open)
      h+='<div class="rg2-tdetail"><p>'+esc(info.desc)+'</p>'
        +'<div class="rg2-tcards">'+info.cards.map(function(c,i){
            return rgMiniCard(c,info.score.indexOf(i)>=0); }).join('')+'</div>'
        +'<p class="rg-tnote">高亮 = 计分牌（计面值筹码、触发 card_scored 小丑）</p></div>';
    return h+'</div>';
  }).join('');
  var host=$('rgModalHost'); if(!host) return;
  host.innerHTML=rgModalShell('牌型一览 · 本局现值',
    '<p class="rg-tnote" style="margin:0 0 12px">点任意一行展开牌型说明与计分示例；等级越高，基础筹码与倍率越大。</p>'
    +'<div class="rg2-tlist">'+rows+'</div>');
}

/* P6-4 牌组矩阵 B 档：13 列（2..A）×4 行（花色）计数格（st.deckMx）；
 * 高亮随选中集联动：选同花→主花色整行 / 顺子→可连点数列 / 对子→同点数列；无选中不高亮 */
function rgDeckHi(){
  var hi={rows:{},cols:{}};
  var cards=rgHandEntries()
    .filter(function(e){ return RG.sel.indexOf(e.i)>=0; })
    .map(function(e){ return e.c; });
  if(!cards.length||!RG.st) return hi;
  var allSame=cards.every(function(c){ return c.s===cards[0].s; });
  if(allSame&&cards.length>=2) hi.rows[cards[0].s]=1;          /* 同花 → 主花色整行 */
  var rankCnt={};
  cards.forEach(function(c){ rankCnt[c.r]=(rankCnt[c.r]||0)+1; });
  Object.keys(rankCnt).forEach(function(r){                    /* 对子 → 同点数列 */
    if(rankCnt[r]>=2) hi.cols[r]=1;
  });
  var ranks=Object.keys(rankCnt).map(Number);
  if(ranks.length===cards.length){                             /* 无重复点数才可能成顺 */
    var win={};
    for(var lo=2;lo<=10;lo++){
      var w=[]; for(var x=0;x<5;x++) w.push(lo+x);
      if(ranks.every(function(r){ return w.indexOf(r)>=0; }))
        w.forEach(function(r){ win[r]=1; });
    }
    if(ranks.every(function(r){ return [2,3,4,5,14].indexOf(r)>=0; }))   /* A 低顺窗 */
      [2,3,4,5,14].forEach(function(r){ win[r]=1; });
    Object.keys(win).forEach(function(r){ hi.cols[r]=1; });    /* 顺子 → 可连点数列 */
  }
  return hi;
}
function rgPaintDeck(){
  var st=RG.st||{}, mx=st.deckMx, hi=rgDeckHi();
  var ranks=[],r;
  for(r=2;r<=14;r++) ranks.push(r);
  var inner;
  if(mx&&mx.length===4){
    var head='<div class="rg2-mxrow rg2-mxhead"><span class="rg2-mxlbl"></span>'
      +ranks.map(function(rr){
        return '<span class="rg2-mxc'+(hi.cols[rr]?' hi':'')+'">'+rgRankTxt(rr)+'</span>';
      }).join('')+'</div>';
    var rows=[0,1,2,3].map(function(s){
      return '<div class="rg2-mxrow'+(hi.rows[s]?' hirow':'')+'">'
        +'<span class="rg2-mxlbl'+(rgRed(s)?' red':'')+'">'+rgSuitChar(s)+'</span>'
        +ranks.map(function(rr){
          var n=(mx[s]&&mx[s][rr-2])||0;
          return '<span class="rg2-mxc'+(hi.cols[rr]?' hi':'')+(n?'':' zero')+'">'+(n||'·')+'</span>';
        }).join('')+'</div>';
    }).join('');
    inner='<div class="rg2-mx">'+head+rows+'</div>'
      +'<p class="rg-tnote"><b>蓝格＝牌堆里还有 · 灰点＝已摸走（含手中与弃牌堆，牌堆抽空会洗回）。</b>'
      +'选中手牌时高亮：同花→整行 / 顺子→可连点数列 / 对子→同点数列。</p>';
  } else {
    inner='<p class="rg-tnote">牌组矩阵数据未就绪（等服务端 deckMx 字段下发后可用）。</p>';
  }
  var host=$('rgModalHost'); if(!host) return;
  host.innerHTML=rgModalShell('牌组矩阵 · 未摸 '+((st.deckLeft!=null)?st.deckLeft:'?')+' 张',inner);
}

/* P6-3 收藏图鉴：POST /api/rogue/dex（带 pass/sig；匿名 403 静默降级，不弹注册门）。
 * 回包 {dex:[id...], all:[51 张 {id,sticker,name,desc}], me:{bestDepth}}。 */
function rgDexFetch(cb){
  if(!LIVE){ MOCK('dex',{},cb); return; }
  var b={};
  if(S.PASS&&S.PASS.id){ b.pass=S.PASS.id; b.sig=S.PASS.sig; }
  fetch('/api/rogue/dex',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(b)})
    .then(function(r){ return gjson(r); })
    .then(function(d){ cb(d&&d.error?String(d.error):null,d); })
    .catch(function(e){ if(e&&e.message==='gate') return; cb('收藏加载失败，再试一次'); });
}
function rgOpenDex(){
  RG.modal='dex';
  rgPaintModal();
  if(RG.dexData) return;
  RG.dexLoading=true;
  rgPaintModal();
  rgDexFetch(function(err,d){
    RG.dexLoading=false;
    if(err||!d||!d.all){
      RG.modal=null; rgPaintModal();
      if(err) rgMsg(String(err),true);
      return;
    }
    RG.dexData=d; rgPaintModal();
  });
}
var RG_DEX_TABS=[['jokers','小丑'],['consumables','消耗品'],['enhance','牌面强化'],['vouchers','信物'],['tags','标签']];
function rgDexTabs(){
  var cur=RG.dexTab||'jokers';
  return '<div class="rg2-dextabs" role="tablist">'+RG_DEX_TABS.map(function(t){
    return '<button type="button" class="rg2-dextab'+(cur===t[0]?' on':'')+'"'
      +' data-rgdextab="'+t[0]+'" role="tab" aria-selected="'+(cur===t[0])+'">'+t[1]+'</button>';
  }).join('')+'</div>';
}
function rgCatCell(it,meta){
  return '<div class="rg2-dexcell rg2-catcell">'
    +'<span class="rg2-caticon" aria-hidden="true">'+esc(it.icon||'✦')+'</span>'
    +'<b>'+esc(it.name||it.id)+'</b><span>'+esc(it.desc||'')+'</span>'
    +(meta?'<em class="rg2-catmeta">'+esc(meta)+'</em>':'')+'</div>';
}
function rgCatSection(title,items,metaFn){
  items=items||[];
  if(!items.length) return '';
  return '<h4 class="rg2-cathead">'+esc(title)+' <small>'+items.length+'</small></h4>'
    +'<div class="rg2-dexgrid rg2-catgrid">'
    +items.map(function(it){ return rgCatCell(it,metaFn?metaFn(it):''); }).join('')+'</div>';
}
function rgPaintDex(){
  var host=$('rgModalHost'); if(!host) return;
  if(RG.dexLoading||!RG.dexData){
    host.innerHTML=rgModalShell('收藏图鉴',
      '<p class="rg-tnote">'+(RG.dexLoading?'加载中…':'收藏数据不可用')+'</p>');
    return;
  }
  var d=RG.dexData, dex=d.dex||[], owned={}, all=d.all||[];
  dex.forEach(function(id){ owned[id]=1; });
  var tab=RG.dexTab||'jokers';
  var head='<div class="rg2-dexchips">'+rgDexTabs()+'</div>';
  if(tab!=='jokers'){
    var cat=d.catalog||{};
    var body='';
    var label='';
    if(tab==='consumables'){
      var by={tarot:[],planet:[],spectral:[]};
      (cat.consumables||[]).forEach(function(x){
        (by[x.kind]||by.tarot).push(x);
      });
      body=rgCatSection('塔罗',by.tarot)+rgCatSection('星球',by.planet)
        +rgCatSection('幻灵',by.spectral);
      label='消耗品';
    } else if(tab==='enhance'){
      body=rgCatSection('增强',cat.enhancements)+rgCatSection('版本',cat.editions)
        +rgCatSection('蜡封',cat.seals);
      label='牌面强化';
    } else if(tab==='vouchers'){
      body=rgCatSection('信物 Voucher',cat.vouchers,function(x){
        return '$'+(Number(x.cost)||0)+' · '+(Number(x.tier)===2?'升级':'基础');
      });
      label='信物';
    } else {
      body=rgCatSection('标签',cat.tags);
      label='标签';
    }
    host.innerHTML=rgModalShell('图鉴 · '+label,
      head+('<div class="rg2-catbody">'+(body||'<p class="rg-tnote">这一页还没有数据。</p>')+'</div>'));
    return;
  }
  /* P11：全量小丑四档分色 + 分档筛选（J2 起含 Legendary）。档位来自
     /api/rogue/dex 的 all[].rarity，前端不建第二份卡表；未解锁也保留档位
     轮廓，收藏进度按档可读。 */
  var stat={all:[0,0]}, flt=RG.dexFilter||'all';
  var rarKeys=['common','uncommon','rare','legendary'];
  rarKeys.forEach(function(k){ stat[k]=[0,0]; });
  all.forEach(function(j){
    var k=rgRarity(j), on=owned[j.id]?1:0;
    stat.all[0]+=on; stat.all[1]++;
    stat[k][0]+=on; stat[k][1]++;
  });
  var chips=[['all','全部']].concat(rarKeys.map(function(k){
    return [k,RG_RARITY[k].cn];
  })).map(function(row){
    var k=row[0], s=stat[k]||[0,0];
    return '<button type="button" class="rg2-dexchip '+(k==='all'?'':rgRarityCls({eff:{rarity:k}}))
      +(flt===k?' on':'')+'" data-rgdex="'+k+'" aria-pressed="'+(flt===k)+'">'
      +row[1]+' <b>'+s[0]+' / '+s[1]+'</b></button>';
  }).join('');
  var cells=all.filter(function(j){ return flt==='all'||rgRarity(j)===flt; }).map(function(j){
    var k=rgRarity(j), rc=rgRarityCls(j);
    if(owned[j.id])
      return '<div class="rg2-dexcell on '+rc+'"><span class="rg2-dexrar">'+RG_RARITY[k].cn+'</span>'
        +'<img src="'+rgSticker(j)+'" alt="" width="64" height="64">'
        +'<b>'+esc(j.name)+'</b><span>'+esc(j.desc)+'</span></div>';
    return '<div class="rg2-dexcell '+rc+'"><span class="rg2-dexrar">'+RG_RARITY[k].cn+'</span>'
      +'<span class="rg2-dexq" aria-hidden="true">?</span><b>未收藏</b></div>';
  }).join('');
  var meLine=(d.me&&d.me.bestDepth)
    ?'<p class="rg-tnote" style="margin:0 0 10px">最深抵达 <b style="color:var(--rg2-amber)">第 '
      +d.me.bestDepth+' 层</b> · 已收藏 '+stat.all[0]+' / '+stat.all[1]+'</p>':'';
  host.innerHTML=rgModalShell('收藏图鉴 · '+stat.all[0]+' / '+stat.all[1],
    meLine+head+'<div class="rg2-dexchips">'+chips+'</div>'
    +(cells?'<div class="rg2-dexgrid">'+cells+'</div>'
           :'<p class="rg-tnote">这一档还没有卡。</p>'));
}
/* 局外首屏战绩（P6-5）：进视图后台拉一次 dex，回包后局部补 bestDepth 行（零轮询） */
function rgPrefetchDex(force){
  if(RG.dexData&&!force) return;
  if(LIVE&&!(S.PASS&&S.PASS.id)){
    /* 进视图时 passBoot 可能还没回来；没通行证就拉 dex 会 403 且以后不再补。
       这里最多重试 3 次，pass 就绪后自动补个人战绩/最佳一手。 */
    if(RG.dexTries<3&&!RG.dexWait){
      RG.dexWait=true;
      setTimeout(function(){
        RG.dexWait=false; RG.dexTries++;
        if(S.view==='rogue'){ rgPrefetchDex(force); if(!RG.token&&!RG.modal) rgPaintHome(); }
      }, 600);
    }
    return;
  }
  RG.dexTries=0;
  rgDexFetch(function(err,d){
    if(err||!d||!d.all) return;
    RG.dexData=d;
    if(!RG.token&&!RG.modal&&S.view==='rogue') rgPaintHome();
  });
}

/* ---------- 动效（B.4）：P0 = A1–A5 全做；P1 做 A6/A7/A8/A10/A11/A12/A13/A14；P2（A15–A20）暂缓 ---------- */
function rgCountTo(el,to,ms,abs,fmt){
  if(!el) return;
  function put(v){ var x=abs?Math.abs(v):v; el.textContent=fmt?fmt(x):String(x); }
  var from=Number(el.dataset.v||el.textContent||0);
  el.dataset.v=to;
  if(ms===0||rgReduce()||from===to){ put(to); return; }
  var t0=null;
  function step(ts){
    if(!t0) t0=ts;
    var p=Math.min(1,(ts-t0)/ms), v=Math.round(from+(to-from)*(1-Math.pow(1-p,3)));
    put(v);
    if(p<1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}
/* 飘字：挂在 .rg-tbl（position:relative）上，按目标元素定位（A4/A6/A7/A8/A12）。
 * T3-C：统一改为「目标上方水平居中」（原来 left-30 硬凑 + 贴着牌顶边，字小又看不清）；
 * rg2-fbig / rg-fscore 大飘字出现后停留 ≥1s 再渐隐（rg2FloatHold + ttl 1750ms），
 * 其余小飘字照旧 900ms 快闪。放不下（目标贴顶）就落到目标下方。 */
function rgFloat(target,text,cls){
  var tbl=$('rgTable'); if(!tbl||!target) return;
  var tr=tbl.getBoundingClientRect(), r=target.getBoundingClientRect();
  var f=document.createElement('span');
  f.className='rg-float '+(cls||'');
  f.textContent=text;
  tbl.appendChild(f);
  var big=cls&&(cls.indexOf('rg2-fbig')>=0||cls.indexOf('rg-fscore')>=0);
  var w=f.offsetWidth, h=f.offsetHeight;
  var left=r.left-tr.left+r.width/2-w/2, top=r.top-tr.top-h-8;
  if(top<2) top=r.bottom-tr.top+8;              /* 目标贴近牌桌顶：改挂下方 */
  f.style.left=Math.max(6,Math.round(left))+'px';
  f.style.top=Math.round(top)+'px';
  rgFxAt(function(){ if(f.parentNode) f.parentNode.removeChild(f); },
    big?1750:(rgReduce()?200:900));
}
/* T5-E：总分 count-up 收尾后，血条单独用 600ms 过渡涨到目标位（rg2-progress i
   的 width 过渡；内联 0.6s 覆盖 CSS 默认 0.45s），再停 400ms 才发下一手——
   「分数跳完 → 条追上来 → 喘口气 → 发牌」三段节奏。reduce 口径不走这里（直跳）。 */
function rgBarGoto(pct){
  var bar=$('rgBar'); if(!bar) return;
  var fill=bar.querySelector('i'); if(!fill) return;
  fill.style.transition='width .6s cubic-bezier(.2,.8,.2,1)';
  fill.style.width=Math.max(0,Math.min(100,pct))+'%';
}
function rgBanner(text,gold,bad){
  var tbl=$('rgTable'); if(!tbl) return;
  var b=document.createElement('div');
  b.className='rg-banner'+(gold?' gold':(bad?' bad':''));
  b.setAttribute('role','status');
  b.textContent=text;
  tbl.appendChild(b);
  rgFxAt(function(){ if(b.parentNode) b.parentNode.removeChild(b); }, 2100);
}
function rgShake(){
  var tbl=$('rgTable'); if(!tbl||rgReduce()) return;
  tbl.classList.remove('rg-shake'); void tbl.offsetWidth; tbl.classList.add('rg-shake');
}
/* ── P6.9 视觉反馈层（无音效，全靠动效说清「哪里变了」） ────────────── */
function rgMoneyTo(el,to,ms){
  if(!el) return;
  var from=Number(el.dataset.v||0);
  el.dataset.v=to;
  if(rgReduce()||from===to){ el.textContent='$'+to; return; }
  var t0=null;
  function step(ts){
    if(!t0) t0=ts;
    var p=Math.min(1,(ts-t0)/ms), v=Math.round(from+(to-from)*(1-Math.pow(1-p,3)));
    el.textContent='$'+v;
    if(p<1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}
/* 幽灵卡：从点击处飞到目标处（买入→槽位 / 卖出→钱包），一张卡去了哪儿看得见 */
function rgGhostFly(rect,html,dest,cls){
  if(!rect||rgReduce()) return;
  var g=document.createElement('div');
  g.className='rg2-ghost '+(cls||'');
  g.innerHTML=html||'';
  g.style.left=rect.left+'px'; g.style.top=rect.top+'px';
  g.style.width=rect.width+'px'; g.style.height=rect.height+'px';
  document.body.appendChild(g);
  var d=dest?dest.getBoundingClientRect():{left:rect.left,top:rect.top-70,
    width:rect.width,height:rect.height};
  var dx=d.left-rect.left+(d.width-rect.width)/2;
  var dy=d.top-rect.top+(d.height-rect.height)/2;
  function drop(){ if(g.parentNode) g.parentNode.removeChild(g); }
  if(typeof g.animate!=='function'){ rgFxAt(drop,300); return; }
  var a=g.animate([
    {transform:'translate(0,0) scale(1) rotate(0deg)',opacity:.96},
    {transform:'translate('+(dx*.55)+'px,'+(dy*.55-26)+'px) scale(.92) rotate(-5deg)',
      opacity:.92,offset:.55},
    {transform:'translate('+dx+'px,'+dy+'px) scale(.3) rotate(9deg)',opacity:0}
  ],{duration:520,easing:'cubic-bezier(.25,.9,.3,1)'});
  a.onfinish=drop;
  rgFxAt(drop,900);
}
/* 达标爆表：分数滚动到终值的同一拍触发——血条冲满+爆光、目标盖章、
   分数盒金光、全桌一闪、CLEAR 飘字。原来只有一行横幅，玩家根本没察觉已达标。 */
function rgBurstClear(){
  var tbl=$('rgTable'); if(!tbl||rgReduce()) return;
  var bar=$('rgBar');
  if(bar){
    var fill=bar.querySelector('i');
    if(fill) fill.style.width='100%';
    bar.classList.remove('rg-full','rg2-burst'); void bar.offsetWidth;
    bar.classList.add('rg-full','rg2-burst');
  }
  var req=tbl.querySelector('.rg2-req b');
  if(req){ req.classList.remove('rg2-cleared'); void req.offsetWidth; req.classList.add('rg2-cleared'); }
  var sb=tbl.querySelector('.rg2-scorebox');
  if(sb){ sb.classList.remove('rg2-gold'); void sb.offsetWidth; sb.classList.add('rg2-gold'); }
  var need=tbl.querySelector('.rg2-need');
  if(need) need.innerHTML='<span><b>✓ 已达标</b></span><span>盲注击破</span>';
  var flash=document.createElement('div');
  flash.className='rg2-clearflash';
  tbl.appendChild(flash);
  rgFxAt(function(){ if(flash.parentNode) flash.parentNode.removeChild(flash); },900);
  rgFloat($('rgScore'),'CLEAR!','rg2-fclear');
}
/* 失败过渡（2026-11-15 用户反馈「最后一手没达标直接跳 GAME OVER」）：
   计分画面冻结后红闪一下，配合 rgShake + 失败横幅，1.4s 后再切终局屏。 */
function rgDeathFlash(){
  var tbl=$('rgTable'); if(!tbl||rgReduce()) return;
  var flash=document.createElement('div');
  flash.className='rg2-deathflash';
  tbl.appendChild(flash);
  rgFxAt(function(){ if(flash.parentNode) flash.parentNode.removeChild(flash); },900);
}
/* ── T3 结算动画（2026-11-14 用户规格重做，每步有视觉停留）──────────────
 * ① 出牌落舞台 → 牌型名居中大字弹出（800ms）
 * ② 非计分牌变灰（breakdown 无 card 事件引用的出牌下标）、计分牌描边高亮
 * ③ 基础筹码事件（breakdown[0] hand）→ 大号「+N 筹码」
 * ④ 逐张计分牌筹码事件（+N 飘字，字号加大描边加粗）
 * ⑤ 小丑逐个（×N 倍率弹跳放大）
 * ⑥ 总分结算：rg2-scorebox 大数字 count-up + 手伤害飘字
 * ⑦ 击破 → 爆条横幅（A11 保留）
 * 节奏：事件步进 500ms、xmult 顿帧 +500ms、总分停留后血条 600ms 涨到位 + 400ms
 * 停顿再发牌（T5-E；过关/终局维持 1400ms 收尾）；reduce 直跳不变。 */
/* P7-3 用户实报：结算动画里小丑/held 的筹码只进 eqtotal，可见的蓝筹码两段
   不动。三段式（基础 + 牌面 + 小丑）后，每个事件都按 ev.after.chips 反推
   牌面段，保证「基础+牌面+小丑」的可见合计 = 服务端当前累计。 */
function rgChipsSync(total){
  var chips=$('rgChips'), b=$('rgChipsB'), c=$('rgChipsC'), j=$('rgChipsJ');
  var bv=b?Number(b.dataset.v||0):0;
  var jv=j?Number(j.dataset.v||0):0;
  if(c){
    var cv=Number(total)-bv-jv;
    rgCountTo(c,cv,0);
  }
  if(chips){
    chips.dataset.v=total;
    chips.title='筹码合计 '+total;
  }
}
/* P8：after 快照的当前总分 = chips × mult × bp // 10000（bp 缺省 10000，
 * 分数级乘区累积在 bp，整数倍率仍在 mult；与服务端 score_play 同口径）。 */
function rgAfterScore(a){
  if(!a) return 0;
  if(a.score!=null) return a.score;
  return Math.floor(Number(a.chips||0)*Number(a.mult||0)
    *Number(a.bp!=null?a.bp:10000)/10000);
}
/* v4 计分流水聚合（任务4，纯展示层）：连续且 (kind,ref,xmult) 三元组相同的
   事件合并为一条——Baron/Mime 的上百条 held ×1.5、钢铁牌持有连触等不再逐条
   播/列；显示「×1.5 ×176」。chips/mult 也要求相同才并（否则「+N 筹码」会
   掺假）；不同来源/不同 ref 不跨组；数学不变，分数照旧用服务端最终值。 */
function rgAggBreakdown(bd){
  var out=[];
  (bd||[]).forEach(function(ev){
    var last=out.length?out[out.length-1]:null;
    if(last
       &&ev.kind===last.ev.kind
       &&String(ev.ref)===String(last.ev.ref)
       &&(Number(ev.xmult)||0)===(Number(last.ev.xmult)||0)
       &&(Number(ev.chips)||0)===(Number(last.ev.chips)||0)
       &&(Number(ev.mult)||0)===(Number(last.ev.mult)||0)){
      last.n++;
      last.ev=ev;                     /* 代表事件取组内最后一条：after = 当前累计真相 */
      return;
    }
    out.push({ev:ev,n:1});
  });
  return out;
}
/* breakdown 单事件（A5/A6/A7/A8/A10；播放序 = §5 冻结算分序 = 数组序）。
   v4：入参可以是聚合组 {ev,n}（rgAggBreakdown 产出）或裸事件——n>1 时倍率
   飘字带次数（×1.5 ×176），其余行为不变。 */
function rgStepFx(row){
  var ev=(row&&row.ev)?row.ev:row;
  var aggN=(row&&row.n)||1;
  var chips=$('rgChips'), mult=$('rgMult'), line=$('rgCount');
  var cb=$('rgChipsB');
  if(ev.kind==='hand'){                                       /* ③ 基础筹码：大号「+N 筹码」 */
    if(line){ line.classList.remove('rg-lit'); void line.offsetWidth; line.classList.add('rg-lit'); }
    rgFloat(chips||line, '+'+(ev.chips||0)+' 筹码', 'rg-fchips rg2-fbig');
    if(cb) rgCountTo(cb, ev.after.chips, 0);
    if(mult) rgCountTo(mult, ev.after.mult, 0);
    rgChipsSync(ev.after.chips);                              /* 牌面/小丑段归零 */
    rgEqNoteUpd();
    return;
  }
  var target=null;
  if(ev.kind==='card'){
    /* P6.9：服务端 ref = 理牌显示序（左→右）直出，与舞台 data-rp 一一对应，不再二次映射 */
    target=document.querySelector('[data-rp="'+ev.ref+'"]');
  }
  else if(ev.kind==='joker') target=document.querySelector('[data-rjslot="'+ev.ref+'"] .rg-joker');
  /* held 的 ref 指向手牌区剩余牌：手牌显示序可能与服务端序不一致，统一退化为计分行脉冲（A10 兜底） */
  if(!target && line){                                        /* A10：ref 定位失败不中断队列 */
    line.classList.remove('rg-lit'); void line.offsetWidth; line.classList.add('rg-lit');
  }
  if(target){
    target.classList.remove('rg-pop','rg-glow','rg2-jfire'); void target.offsetWidth;
    /* T3-D（bug 修复）：这里原来是 classList.add('rg-glow rg2-jfire')——一个带空格
       的字符串；DOMTokenList.add 不切分空格、直接抛 SyntaxError，小丑事件回调
       当场夭折（定时器错误静默），小丑牌本体永远不动、连「小丑触发」飘字都不出。
       拆成两个独立 token，弹跳+发光（rg2JFire 300ms）才真正落地。 */
    if(ev.kind==='joker') target.classList.add('rg-glow','rg2-jfire');
    else target.classList.add('rg-pop');
  }
  /* P6.9：小丑进场要「看得见」——卡片金边脉冲 + 计分区一跳 + 触发飘字，
     因为选牌阶段不再预告小丑加成，增益全靠出牌后这段动画交代。
     T5-C（用户实测：多只小丑连发时飘字叠在同一位置）：一张小丑一次触发只出
     一条 +N 飘字，锚到它自己的小丑卡上方（#rgJrow 对应槽位，随 500ms 步进逐个
     冒出），字号/停留时长对齐手牌加分飘字标准（rg2-fbig 26px，出现→停 ~1s→渐隐
     ttl 1.75s）；「小丑触发」字样只在无任何数值贡献时兜底出现。倍率盒的 ×N 弹跳
     与金「×N」飘字保留。 */
  if(ev.kind==='joker'){
    if(line){ line.classList.remove('rg2-hot'); void line.offsetWidth; line.classList.add('rg2-hot'); }
    if(!ev.chips&&!ev.mult&&!ev.xmult)
      rgFloat(target||line,'小丑触发','rg2-fjoker');
    if(target) rgFxAt(function(){ target.classList.remove('rg2-jfire'); },500);
  }
  if(ev.chips){
    /* ④ 计分牌筹码飘字加大（≥20px + 描边）；小丑跟进同一档（T5-C），held 照旧。
       v4 聚合组带次数（+50（×3）），说明这条代表 N 次相同触发。 */
    rgFloat(target||line,'+'+ev.chips+(aggN>1?('（×'+aggN+'）'):''),
      (ev.kind==='card'||ev.kind==='joker')?'rg-fchips rg2-fbig':'rg-fchips');
    if(ev.kind==='joker'||ev.kind==='held'){                  /* 小丑/持有筹码进第三段 */
      /* v4 聚合组：一次代表 N 次相同触发，累计要乘回条数（after 总值才是真相） */
      RG.jokerChips=(RG.jokerChips||0)+ev.chips*aggN;
      var j=$('rgChipsJ'), jp=$('rgChipsJPlus');
      if(j){
        j.style.display='';
        if(jp){ jp.style.display=''; jp.textContent=RG.jokerChips<0?'−':'+'; }
        rgCountTo(j,RG.jokerChips,0,true);
      }
    }
  }
  if(ev.mult){
    /* T5-C：小丑加倍的「+N 倍」也升到大飘字档；同一只小丑既有筹码又有倍率时
       只出筹码那条（两张飘字同点重叠会重演叠字），倍率变化由倍率盒滚动交代。
       P7-3 观感：倍率药丸轻脉冲，让「+N 倍」落点更醒目（数值滚动仍由下方
       ev.after 统一做，不重复添加）。 */
    if(!(ev.kind==='joker'&&ev.chips))
      rgFloat(target||line,'+'+ev.mult+' 倍'+(aggN>1?('（×'+aggN+'）'):''),
        ev.kind==='joker'?'rg-fmult rg2-fbig':'rg-fmult');
    if(mult){ mult.classList.remove('rg2-mhit'); void mult.offsetWidth; mult.classList.add('rg2-mhit'); }
  }
  if(ev.xmult){                                               /* A8：倍率大弹跳 amber→red + 金「×N」 */
    if(mult){ mult.classList.remove('rg-xhot'); void mult.offsetWidth; mult.classList.add('rg-xhot'); }
    rgFloat(mult||line,'×'+ev.xmult+(aggN>1?(' ×'+aggN):''),'rg-fx');
  }
  if(ev.money){                                               /* P7-4 金封/幸运到账 */
    rgFloat(target||line,'+$'+ev.money,'rg-fmoney');
  }
  if(ev.after){
    rgChipsSync(ev.after.chips);                              /* 蓝计 = 当前累计（三段合计） */
    rgEqNoteUpd();                                            /* 尾注明细随三段目标值刷新 */
    rgCountTo(mult, ev.after.mult, 0);
    var bp=$('rgBp');
    if(bp){
      bp.textContent=rgBpText(ev.after.bp);
      bp.hidden=!bp.textContent;
    }
    var total=line?line.querySelector('.rg2-fcscore'):null;
    if(total){
      var score=rgAfterScore(ev.after);
      rgCountTo(total, score, 0, false, rgBig);
      total.title='精确值 '+score;
    }
  }
}
/* T1：eqtotal 下「基础 N · 牌面 N」明细小字随事件原地刷新（小丑筹码出现时补尾注） */
function rgEqNoteUpd(){
  var note=$('rgEqNote'); if(!note) return;
  var b=$('rgChipsB'), c=$('rgChipsC');
  var s='基础 '+(b?Number(b.dataset.v||0):0)+' · 牌面 '+(c?Number(c.dataset.v||0):0);
  if(RG.jokerChips) s+=' · 小丑 '+(RG.jokerChips<0?'−':'+')+Math.abs(RG.jokerChips);
  note.textContent=s;
}
/* ① 牌型名居中大字弹出（800ms 停留后淡出） */
function rgTypePop(htype){
  var tbl=$('rgTable'); if(!tbl) return;
  var p=document.createElement('div');
  p.className='rg2-typepop';
  p.setAttribute('role','status');
  p.textContent=TYPE_CN[htype]||htype;
  tbl.appendChild(p);
  rgFxAt(function(){ if(p.parentNode) p.parentNode.removeChild(p); }, 950);
}
/* ② 非计分牌变灰 + 计分牌描边：retrigger 复跑也归 kind:"card" 同 ref，天然并入计分集 */
function rgDimPlayed(scored){
  var played=$('rgPlayed'); if(!played) return;
  var cards=played.querySelectorAll('[data-rp]');
  Array.prototype.forEach.call(cards,function(el){
    var i=Number(el.getAttribute('data-rp'));
    el.classList.add(scored[i]?'rg2-scoring':'dim');
  });
}
/* play 回包显示队列（B.3.2）：出牌卡落已出牌区 → 牌型大字 → 变灰 → 逐事件步进
 * → 手伤害飘字 → roundScore 滚动 → 盲注击破横幅（900ms 后进提现屏，T4）或终局
 * 结算卡。权威状态已全量落 RG，显示按队列释放。 */
function rgBonesSaved(d){
  return d.blindCleared&&d.state.roundScore<d.state.blindReq;
}
function rgRunPlayFx(d,playedCards){
  rgFxClear();
  var gen=RG_FX.gen;
  /* ref 映射必须趁 RG.st 还是出牌前快照时算（d.state 的 hand 已换新牌） */
  var prevPh=(RG.st&&(Number(RG.st.bossPhases)||0)>=2)?(Number(RG.st.bossPhase)||0):0;

  RG.st=d.state;
  var bonesSaved=rgBonesSaved(d);
  var clearText=bonesSaved?'骨头保命 · 过关':'✓ 达标 · 盲注击破！';
  RG.bossTouched=true;                          /* v4：出过牌，「放弃阶段」按钮收起 */
  RG.sel=[]; RG.played=playedCards; RG.anim=true; RG.jokerChips=0;
  /* 计分区从「牌型等级」起算，最终分由 breakdown 逐事件滚动揭晓（预览已含
     确定性小丑，玩家可先看到预期；回包逐事件仍逐步累加）。 */
  var first=(d.breakdown&&d.breakdown[0])||null;
  RG.playBase=(first&&first.after)?{
    handType:d.handType, level:{chips:first.after.chips,mult:first.after.mult},
    chips:first.after.chips, mult:first.after.mult,
    bp:(first.after.bp!=null?first.after.bp:10000),
    base:first.after.chips, cardChips:0,
    score:rgAfterScore(first.after), notes:[]
  }:null;
  function finish(){
    RG.hold=null; RG.played=null; RG.anim=false; RG.playBase=null; RG.jokerChips=0; RG.refMap=null;
    if(d.blindCleared){
      /* 击破横幅打在当前（已计完分的）盲注画面上，900ms 后进提现屏 → 商店（T4） */
      var tbl=$('rgTable');
      if(tbl&&!rgReduce()){
        h_set(tbl.outerHTML);                   /* 冻结这一帧的盲注画面 */
        rgShake();
        var bar=$('rgBar');                     /* 血条满格闪白（A11） */
        if(!bonesSaved&&bar){ bar.classList.remove('rg-full'); void bar.offsetWidth; bar.classList.add('rg-full'); }
        rgBanner(clearText,true);
        if(d.gain!=null) toastGrant(d.gain,'肉鸽牌局');
        rgFxAt(function(){ if(gen!==RG_FX.gen) return; rgGotoCashout(); }, 900);
        return;
      }
      rgBanner(clearText,true);
      if(d.gain!=null) toastGrant(d.gain,'肉鸽牌局');
      rgGotoCashout();
      return;
    }
    if(d.over){
      /* 2026-11-15 用户反馈：最后一手没达标不能直接跳 GAME OVER——先冻结本手
         计分画面，红闪 + 失败横幅停 1.4s，再进终局屏。reduce 走下面的直跳。 */
      var tbl=$('rgTable');
      if(tbl&&!rgReduce()){
        h_set(tbl.outerHTML);                   /* 冻结这一帧的计分画面 */
        rgShake();
        rgDeathFlash();
        rgBanner('✗ 没达标 · 本局终了',false,true);
        rgFxAt(function(){
          if(gen!==RG_FX.gen) return;
          rgClear();                            /* 终局清快照（B.3.7） */
          rgPaint();
        }, 1400);
        return;
      }
      rgClear();                                /* 终局清快照（B.3.7） */
      rgPaint();
      rgBanner('本局终了');
      return;
    }
    rgPaint();
    rgSave();
    rgPhaseToast(d,prevPh);
  }
  if(rgReduce()){                               /* reduce：数字直跳终值、无位移（含跳过提现屏） */
    RG.hold=null; RG.played=null; RG.anim=false; RG.playBase=null; RG.refMap=null;
    if(d.over){ rgClear(); rgPaint(); }
    else if(d.blindCleared){
      if(bonesSaved) rgMsg(clearText);
      rgOpenShop();
      if(d.gain!=null) toastGrant(d.gain,'肉鸽牌局');
    }
    else { rgPaint(); rgSave(); }
    rgPhaseToast(d,prevPh);
    return;
  }
  rgPaint();                                    /* 出牌卡落已出牌区（下排仍是旧手牌） */
  var scored={};
  d.breakdown.forEach(function(ev){             /* T3-A：ref 经映射换算成显示下标再标蓝环 */
    if(ev.kind==='card') scored[ev.ref]=1;
  });
  var t=120;
  rgFxAt(function(){ if(gen!==RG_FX.gen) return; rgTypePop(d.handType); }, t);  /* ① 牌型大字 */
  t+=800;
  rgFxAt(function(){ if(gen!==RG_FX.gen) return; rgDimPlayed(scored); }, t);    /* ② 变灰/描边 */
  t+=420;
  /* ③④⑤ 逐事件（v4 聚合：连续相同 (kind,ref,xmult) 并成一条播，见 rgAggBreakdown） */
  var agg=rgAggBreakdown(d.breakdown), mergedAny=false, totalMs=0;
  var steps=agg.map(function(g){
    if(g.n>1) mergedAny=true;
    return g.n<=1?500:Math.min(500,Math.max(150,60*g.n));   /* 合并条压缩：每条 ≤60ms，组内下限 150ms */
  });
  if(mergedAny){
    totalMs=steps.reduce(function(a,b){ return a+b; },0);
    if(totalMs>4000){                                       /* 总时长封顶 4s（只在发生合并时介入） */
      var _f=4000/totalMs;
      steps=steps.map(function(ms){ return Math.max(80,Math.round(ms*_f)); });
    }
  }
  agg.forEach(function(g,i){
    rgFxAt(function(){ if(gen!==RG_FX.gen) return; rgStepFx(g); }, t);
    t+=steps[i]||500;
    if(g.n<=1&&g.ev.xmult&&Math.abs(g.ev.xmult)>=2) t+=500; /* 顿帧只给单条大倍率 */
  });
  rgFxAt(function(){ if(gen!==RG_FX.gen) return;
    rgFloat($('rgPlayed'), '+'+d.score, 'rg-fscore');                     /* A4 手伤害飘字 */
    rgCountTo($('rgScore'), d.state.roundScore, 800, false, rgBig);       /* roundScore 滚动 */
    if(bonesSaved){
      rgBarGoto(d.state.roundScore/d.state.blindReq*100);
      var reqLabel=$('rgTable').querySelector('.rg2-req small');
      reqLabel.textContent='至少得分 · 还差 '+(d.state.blindReq-d.state.roundScore);
      var need=$('rgTable').querySelector('.rg2-need');
      need.innerHTML='<span class="rg2-needstate ok">保命过关</span>';
    } else if(d.blindCleared) rgBurstClear();
  }, t);
  /* T5-E（用户实测「总分跳完立刻发牌」太赶）：count-up 800ms 收尾 → 血条 600ms
     涨到目标位 → 停 400ms → 再发牌。过关路径 rgBurstClear 已把血条打满（提现屏
     前置保留不动），终局无需涨条——两路径维持原 1400ms 收尾。
     v4 多阶段：血条比例按段算（rgBarPct），不再用 roundScore/blindReq 直除。 */
  var tail=1400;
  if(!d.blindCleared&&!d.over){
    rgFxAt(function(){ if(gen!==RG_FX.gen) return;
      rgBarGoto(rgBarPct(d.state)); }, t+800);
    tail=1800;
  }
  t+=tail;
  rgFxAt(function(){ if(gen!==RG_FX.gen) return; finish(); }, t);
}
/* v4 §9 过段提示：bossPhase 在回包里变了（且本手没直接过关）→ 状态栏报一段。
   对比新旧 state 检测（prevPh 在 RG.st 被回包覆盖前抓的）；纯展示，权威在服务端。 */
function rgPhaseToast(d,prevPh){
  if(!d||!d.state) return;
  var st=d.state;
  if(d.blindCleared||d.over) return;
  if((Number(st.bossPhases)||0)<2) return;
  var np=Number(st.bossPhase)||0;
  if(np>prevPh&&prevPh>=1) rgMsg('击破第 '+prevPh+' 段！还剩 '+(np-1>=0?(Number(st.bossPhases)-np):0)+' 段'
    +(Number(st.bossPhaseLeft)>0?(' · 本段还差 '+rgBig(st.bossPhaseLeft)+' 分'):''));
}
/* ── T4 提现屏（Balatro Cash Out 式，2026-11-14）：过关横幅后、商店前插一屏 ──
 * 纯展示层：payout 已在过关时由服务端入账（gq/games/rogue_core._settle_blind），
 * shop.gain 明细就是数据源，这里只演「收钱」的仪式感。reduce 口径跳过。 */
function rgGotoCashout(){
  RG.played=null; RG.anim=false;
  if(RG.shop){ rgPaintCashout(); return; }
  var tok=RG.token;
  rgGetState(tok,function(err,d){
    if(RG.token!==tok) return;
    if(err||!d||!d.state){ rgMsg('商店加载失败，重进视图可恢复',true); return; }
    RG.st=d.state; RG.shop=d.shop||null;
    if(!RG.shop){ rgPaint(); return; }          /* 无商店数据兜底：直接进店 */
    rgPaintCashout();
  });
}
function rgPaintCashout(){
  var g=(RG.shop&&RG.shop.gain)||{base:0,hands:0,interest:0,total:0}, st=RG.st||{};
  h_set('<div class="tbl rg-tbl rg2-tbl rg2-cashtbl" id="rgTable">'
    +'<div class="rg2-cash" role="status" aria-label="本关提现">'
    +'<div class="rg2-kicker">'+(st.roundScore<st.blindReq?'骨头保命 · 过关':'BLIND CLEARED · 盲注击破')+'</div>'
    +'<div class="rg2-cashtitle">提现：<b class="rg-money" id="rgCashNum" data-v="'+g.total+'">$'
    +g.total+'</b></div>'
    +'<div class="rg2-cashrows">'
    +'<div class="rg2-cashrow"><span>第 '+(Number(st.depth)||1)+' 层 · 本关得分</span><b>'+rgBig(st.roundScore||0)+'</b></div>'
    +'<div class="rg2-cashrow"><span>击败奖励</span><b>$'+g.base+'</b></div>'
    +(g.discards!=null
      ? '<div class="rg2-cashrow"><span>剩余出牌奖励（绿牌组 $2/手）</span><b>$'+g.hands+'</b></div>'
        +'<div class="rg2-cashrow"><span>剩余弃牌奖励（$1/次）</span><b>$'+g.discards+'</b></div>'
      : '<div class="rg2-cashrow"><span>剩余出牌 '+g.hands+' 次（每次 $1）</span><b>$'+g.hands+'</b></div>'
        +'<div class="rg2-cashrow"><span>利息</span><b>$'+(g.interest||0)+'</b></div>')
    /* CC2 合约奖金（击破赏金/里程碑/专型过关奖）：非零才显示，已计入 total */
    +(g.ccBoss?'<div class="rg2-cashrow"><span>合约 · 击破赏金</span><b>$'+g.ccBoss+'</b></div>':'')
    +(g.ccAnte?'<div class="rg2-cashrow"><span>合约 · 里程碑</span><b>$'+g.ccAnte+'</b></div>':'')
    +(g.ccTypeReward?'<div class="rg2-cashrow"><span>合约 · 专型过关奖</span><b>$'+g.ccTypeReward+'</b></div>':'')
    +'</div>'
    +'<button type="button" class="btn primary rg2-cashbtn" data-rgact="cashgo">提现 →</button>'
    +'</div></div>');
}
function rgCashGo(){
  if(RG.cashing) return;
  RG.cashing=true;
  var btn=document.querySelector('#rgHost [data-rgact="cashgo"]');
  if(btn) btn.disabled=true;
  if(rgReduce()){ rgOpenShop(); return; }       /* reduce：跳过动画直接进商店 */
  /* T3-B（bug 修复）：大数字从进屏起就稳定显示 $X，点击后保持 $X 不动
     ——原来这里 dataset.v=0 + rgMoneyTo(0→X) 会把屏上数字先砸成 $0 再滚回，
     即用户实测的「扣成 0 再跳回原值」闪跳；count-up 已由进屏时一次性完成，
     此处不再动数字，只弹一下强调，随后进商店（钱包直接显最终值）。 */
  var el=$('rgCashNum');
  if(el){
    el.classList.remove('rg-pop'); void el.offsetWidth; el.classList.add('rg-pop');
  }
  rgFxAt(function(){ rgOpenShop(); }, 650);
}
/* 过关后进商店：§5 的 play 回包不带 shop，商店数据走一次 GET state（rogue 无轮询，此为一次性拉取） */
function rgOpenShop(){
  RG.played=null; RG.anim=false; RG.cashing=false;
  if(RG.shop){ rgPaint(); return; }
  var tok=RG.token;
  rgGetState(tok,function(err,d){
    if(RG.token!==tok) return;
    if(err||!d||!d.state){ rgMsg('商店加载失败，重进视图可恢复',true); return; }
    RG.st=d.state; RG.shop=d.shop||null;
    rgPaint();
  });
}

/* ---------- 动作 ---------- */
function rgSkip(){
  if(RG.pending||RG.anim||!RG.st||!RG.st.canSkip||RG.useMode) return;
  var tok=RG.token, prev=RG.st.blindName;
  confirmAction({
    title:'跳过'+prev+'？',
    body:'放弃本关过关奖励和商店，随机获得标签，直接进入下一关。',
    okText:'跳过并拿标签', cancelText:'继续打这关', danger:true,
    onConfirm:function(){
      return new Promise(function(resolve,reject){
        RG.pending=true;
        rgPost('skip',{token:tok},function(err,d){
          RG.pending=false;
          if(err){ reject(new Error(String(err.error||err))); return; }
          if(d.state.token!==RG.token){ resolve(true); return; }
          rgMsg('');
          RG.st=d.state; RG.shop=null; RG.sel=[]; RG.played=null;
          RG.lastDealKey=null; RG.hold=null;
          rgSave(); rgPaint();
          rgBanner('跳过 '+prev+' · 获得标签');
          if(d.gained.length) rgTagReveal(d.gained);
          resolve(true);
        });
      });
    }
  });
}
/* v4 §9.3 战前放弃多阶段分段：POST /api/rogue/bossphase {token}（服务端
   boss_phase_skip 权威：非多阶段 / 已出牌 / 已放弃过一律 400）。成功用回包
   state 重绘——bossPhases 归 0，血条回到普通单段，不拿多阶段迎战奖励。 */
function rgBossPhaseGiveup(){
  if(RG.pending||RG.anim||!RG.st||RG.st.phase!=='blind') return;
  if((Number(RG.st.bossPhases)||0)<2||RG.st.bossPhaseSkipped) return;
  RG.pending=true;
  Array.prototype.forEach.call(document.querySelectorAll('[data-rgact="bossphase"]'),
    function(b){ b.disabled=true; });
  var tok=RG.token;
  rgPost('bossphase',{token:RG.token},function(err,d){
    RG.pending=false;
    if(err){ rgMsg(String(err.error||err),true); rgPaint(); return; }
    if(d.state&&d.state.token!==tok){ rgPaint(); return; }   /* 回包 token 不符：整包丢弃 */
    RG.st=d.state; RG.sel=[];
    RG.bossTouched=true;                          /* 按钮不再出现（bossPhases 已清 0，双保险） */
    rgSave(); rgPaint();
    rgMsg('已放弃分段，按普通 Boss 打');
  });
}
/* 认输（2026-11-15 用户反馈：The Mouth/The Eye 等限制可能让剩余手牌无解，
   弃牌又用完，玩家没有投降入口）。站内确认弹窗 → 服务端按当前深度正常
   终局结算（等同失败），已过节点积分照常入账，不能撤回。 */
function rgConcede(){
  if(RG.pending||RG.anim||!RG.st||RG.st.phase!=='blind'||RG.useMode) return;
  var depth=RG.st.depth;
  confirmAction({
    title:'认输并结束本局？',
    body:'当前最深抵达第 '+depth+' 层。认输按失败结算，已过节点的积分照常入账，不能撤回。',
    okText:'认输并结算', danger:true, failText:'认输失败，稍后再试',
    onConfirm:function(){
      return new Promise(function(resolve,reject){
        RG.pending=true;
        rgPost('concede',{token:RG.token},function(err,d){
          RG.pending=false;
          if(err){ rgPaint(); reject(new Error(String(err.error||err))); return; }
          RG.anim=false; RG.hold=null; RG.played=null; RG.sel=[];
          RG.useMode=null; RG.modal=null; RG.playBase=null;
          if(d.state) RG.st=d.state;
          rgMsg('');
          rgClear(); rgPaint();
          if(d.gain!=null) toastGrant(d.gain,'肉鸽牌局');
          resolve(true);
        });
      });
    }
  });
}
function rgNew(){
  if(RG.pending||RG.anim) return;
  RG.pending=true; rgFxClear();
  rgMsg('');
  rgPaintHome();
  /* 危机合约：确认过的选择整包提交（空选择不传 cc 字段 = 普通开局零漂移）。
     道具：本地携带选择提交（'' = 不带）；服务端开局成功才扣库存，
     携带选择保留，下一局可继续带（库存不够服务端 400 明说）。 */
  var ccs=RG.ccSel||{}, cc=null;
  if((ccs.debuffs||[]).length||(ccs.buffs||[]).length)
    cc={debuffs:(ccs.debuffs||[]).slice(),buffs:(ccs.buffs||[]).slice(),
        specialty:ccs.specialty||''};
  /* 挑战局：CC 与道具都不提交（服务端对两者都会 400；之前存的选择只保留
     在本地，取消挑战后可继续用）。 */
  rgPost('new',{deck:RG.deckSel||'normal',stake:RG.stakeSel||'white',
                challenge:RG.challengeSel||'',
                cc:(RG.challengeSel?null:cc),
                item:(RG.challengeSel?'':(RG.itemSel||''))},function(err,d){
    RG.pending=false;
    if(err){ rgMsg(String(err.error||err),true); rgPaintHome(); return; }
    RG.token=d.token; RG.st=d.state; RG.shop=null; RG.sel=[]; RG.lastDealKey=null; RG.bubble=null; rgTipHide(); RG.upgOpen=true; RG.cashing=false;
    RG.useMode=null; RG.pack=null; RG.packSel=[]; RG.packChoose=1; RG.packName=''; RG.consUid=null; RG.modal=null;
    RG.bossTouched=false; RG.bossTouchDepth=0;    /* v4：新局重置「放弃阶段」可见性 */
    rgSave(); rgPaint();
  });
}
function rgPlay(){
  if(RG.pending||RG.anim||RG.useMode||!RG.st||RG.st.phase!=='blind') return;
  if(!RG.sel.length||RG.st.hands<=0) return;
  var blk=rg2Blocked();                       /* P7-2：词条压制，本地先挡（服务端仍权威） */
  if(blk){ rgMsg(blk,true); return; }
  /* 按显示左→右序收集原始手牌下标；服务端 cards 接受 int，重复牌不会错位 */
  var entries=rgHandEntries(), cards=[], send=[];
  entries.forEach(function(e){
    if(RG.sel.indexOf(e.i)>=0){ cards.push(e.c); send.push(e.i); }
  });
  var tok=RG.token;
  /* 冻结旧显示：手=未选中的牌（服务端已把新牌算好，动画期间先不给看）。
     phase 一并冻结成 blind：最后一手没达标时回包 state.phase 已是 over，
     不盖住 phase 的话 rgPaint 会立刻切终局屏、吞掉算分动画（2026-11-15 用户实报）。 */
  RG.hold={ phase:'blind',
            hand:entries.filter(function(e){ return RG.sel.indexOf(e.i)<0; })
                        .map(function(e){ return e.c; }),
            hands:RG.st.hands, discards:RG.st.discards, deckLeft:RG.st.deckLeft,
            roundScore:RG.st.roundScore };
  RG.pending=true; rgPaint();
  rgPost('play',{token:RG.token,cards:send},function(err,d){
    RG.pending=false;
    if(err){ RG.hold=null; RG.sel=[]; rgMsg(String(err.error||err),true); rgPaint(); return; }
    if(d.state&&d.state.token!==tok){ RG.hold=null; return; }   /* 回包 token 不符：整包丢弃（B.5） */
    if(d.voided){
      /* 0 分空过（2026-11-17 用户拍板）：The Eye/Mouth 下打异型/重复牌型 —— 不播
         算分动画（breakdown 为空），直接落状态 + 红字说明；手数打空就是终局。 */
      RG.hold=null; RG.played=null; RG.anim=false;
      RG.st=d.state; RG.sel=[];
      rgSave(); rgPaint();
      if(rgBonesSaved(d)) rgMsg('本手 0 分 · 骨头保命过关');
      else rgMsg(d.voidReason||'本手 0 分',true);
      return;
    }
    rgMsg('');
    rgRunPlayFx(d,cards);
  });
}
function rgDiscard(){
  if(RG.pending||RG.anim||RG.useMode||!RG.st||RG.st.phase!=='blind') return;
  if(!RG.sel.length||RG.st.discards<=0) return;
  /* 显示左→右序的原始手牌下标；重复牌各选各的 */
  var entries=rgHandEntries(), cards=[];
  entries.forEach(function(e){ if(RG.sel.indexOf(e.i)>=0) cards.push(e.i); });
  var tok=RG.token;
  RG.pending=true; rgPaint();
  rgPost('discard',{token:RG.token,cards:cards},function(err,d){
    RG.pending=false;
    if(err){ rgMsg(String(err.error||err),true); RG.sel=[]; rgPaint(); return; }
    if(d.state&&d.state.token!==tok) return;
    RG.st=d.state; RG.sel=[]; RG.played=null;
    RG.bossTouched=true;                          /* v4：弃过牌也收起「放弃阶段」 */
    rgSave(); rgPaint();
  });
}
/* 商店交易快照：点击瞬间记下锚点/卡面/金额，回包重建后把「变化」演出来 */
var RG_SHOPFX={action:null,arg:null,prevMoney:0,prevUids:[],ghost:'',ghostRect:null};
function rgShelfStagger(){
  var cards=document.querySelectorAll('#rgHost .rg2-shopcard');
  Array.prototype.forEach.call(cards,function(c,i){
    if(typeof c.animate!=='function') return;
    c.animate([{opacity:0,transform:'translateY(10px) scale(.96)'},
               {opacity:1,transform:'none'}],
      {duration:280,delay:i*55,easing:'cubic-bezier(.2,.8,.2,1)'});
  });
}
function rgShopFxPlay(action,arg){
  if(rgReduce()) return;
  var fx=RG_SHOPFX, money=$('rgMoney');
  var now=RG.st?RG.st.money:fx.prevMoney, delta=now-fx.prevMoney;
  /* ① 钱：数字滚动 + 高亮 + 明确飘 +$N / −$N（买了什么、卖了多少钱一眼可见） */
  if(money){
    rgMoneyTo(money,now,420);
    money.classList.remove('rg-pop','rg2-money-hit'); void money.offsetWidth;
    money.classList.add('rg2-money-hit');
    if(delta) rgFloat(money,(delta>0?'+':'−')+'$'+Math.abs(delta),
      delta>0?'rg2-fplus':'rg2-fminus');
  }
  if(action==='buy'){
    /* ② 卡从货架飞进 OWNED 槽 + 落位金光 + 货架 stagger 补位 */
    var added=(RG.st.jokers||[]).filter(function(j){
      return fx.prevUids.indexOf(String(j.uid))<0; });
    var slot=null;
    if(added.length){
      var all=document.querySelectorAll('#rgHost [data-rgj]');
      for(var i=0;i<all.length;i++)
        if(String(all[i].getAttribute('data-rgj'))===String(added[0].uid)){
          slot=all[i].closest('.rg2-jslot')||all[i]; break; }
    }
    if(fx.ghostRect) rgGhostFly(fx.ghostRect,fx.ghost,slot||money,'rg2-ghost-buy');
    if(slot){
      slot.classList.remove('rg2-landed'); void slot.offsetWidth;
      slot.classList.add('rg2-landed');
      rgFloat(slot,'+ '+added[0].name,'rg2-fplus');
    }
    rgShelfStagger();
  } else if(action==='sell'){
    /* ③ 卡飞向钱包 + 空槽收拢 */
    if(fx.ghostRect) rgGhostFly(fx.ghostRect,fx.ghost,money,'rg2-ghost-sell');
    var empty=document.querySelector('#rgHost .rg2-jph');
    if(empty){ empty.classList.remove('rg2-vacate'); void empty.offsetWidth; empty.classList.add('rg2-vacate'); }
  } else if(action==='reroll'){
    rgShelfStagger();
  } else if(action==='buy_pack'){
    rgShelfStagger();
  } else if(action==='upgrade'){
    var ups=document.querySelectorAll('#rgHost [data-rgup]'), up=null;
    for(var k=0;k<ups.length;k++)
      if(ups[k].getAttribute('data-rgup')===String(arg)){ up=ups[k]; break; }
    if(up){
      up.classList.remove('rg2-upgraded'); void up.offsetWidth; up.classList.add('rg2-upgraded');
      rgFloat(up,'+10 筹码 · +1 倍率','rg2-fplus');
    }
  }
}
/* ---------- P7-3 消耗品使用 / 补充包 ---------- */
function rgUseConsumable(uid,cards){
  if(RG.pending||RG.anim||!RG.st) return;
  /* 用前快照：回包时这张已离槽，RG.st.consumables 里找不到了（提示文案要用
     effect 区分「愚者复制消耗品」和「安卡/咒术复制/附魔小丑」）。 */
  var used0=rgConsByUid(uid)||null;
  RG.pending=true; rgPaint();
  rgPost('use',{token:RG.token,uid:uid,cards:cards||null},function(err,d){
    RG.pending=false;
    if(err){
      var message=String(err.error||err);
      if(RG.useMode) RG.useMode.error=message;
      else rgMsg(message,true);
      rgPaint();
      return;
    }
    if(d.state&&d.state.token!==RG.token){ rgPaint(); return; }
    RG.st=d.state;
    if(d.shop) RG.shop=d.shop;
    RG.useMode=null; RG.sel=[]; RG.modal=null; RG.consUid=null;
    rgSave(); rgPaint();
    if(d.used){
      var det=d.detail||{};
      var eff=(used0&&used0.effect)||'';
      var name=(d.used&&d.used.name)||(used0&&used0.name)||'消耗品';
      var msg='已使用 '+name;
      var js=(RG.st&&RG.st.jokers)||[];
      if(eff==='copy_last'){
        var cc=null, arr=(RG.st&&RG.st.consumables)||[];
        for(var ci=0;ci<arr.length;ci++) if(arr[ci].id===det.copied){ cc=arr[ci]; break; }
        msg='已复制「'+(cc?cc.name:det.copied)+'」到消耗品槽';
      }
      else if(eff==='copy_joker_wipe'||eff==='joker_edition_wipe'){
        /* 安卡/咒术的 detail 也带 copied/joker，但它复制的是**小丑**——旧文案
           跟着愚者那条分支走，会显示「已复制 rg_baron 到消耗品槽」（2026-11-18
           实测抓到：名字还是内部 id）。这里按 uid/id 到现存小丑里取中文名。 */
        var nm='',cnt=0,ji;
        for(ji=0;ji<js.length;ji++){
          if(det.uid!=null&&String(js[ji].uid)===String(det.uid)) nm=js[ji].name;
          if(js[ji].id===det.copied) cnt++;
        }
        for(ji=0;ji<js.length&&!nm;ji++) if(js[ji].id===det.joker) nm=js[ji].name;
        if(!nm) nm=det.copied||det.joker||'';
        var dit=Number(det.destroyed)||0;
        msg=(eff==='copy_joker_wipe')
          ?('已复制「'+nm+'」→ 现有 '+(cnt||1)+' 张，销毁 '+dit+' 张其他小丑')
          :('「'+nm+'」变为多彩（×1.5），销毁 '+dit+' 张其他小丑');
      }
      else if(det.money!=null&&det.gain!=null) msg+=' · '+(det.gain>=0?'+$':'-$')+Math.abs(det.gain);
      else if(det.handType){
        /* 2026-11-15 用户反馈：升级要当场看得见——「对子 升到 L2（25×3）」。 */
        var now=det.now||{};
        msg+=' · '+(TYPE_CN[det.handType]||det.handType)+' 升到 L'+det.level
          +(now.chips!=null?('（'+now.chips+'×'+now.mult+'）'):'');
      }
      rgMsg(msg);
    }
  });
}
function rgSellConsumable(uid){
  if(RG.pending||RG.anim||!RG.st) return;
  var c=rgConsByUid(uid);
  if(!c) return;
  /* 2026-11-19 用户拍板：卖消耗品同样二次确认（与小丑牌/跳关一致），防手机误触 */
  var price=Number(c.sellV)||1;
  confirmAction({
    title:'卖掉「'+c.name+'」？',
    body:'卖出后获得 $'+price+'。这是一次性消耗品，卖出后不能找回，不能撤销。',
    okText:'卖掉并 +$'+price, cancelText:'先留着', danger:true,
    onConfirm:function(){ return rgSellConsumableNow(uid); }
  });
}
function rgSellConsumableNow(uid){
  RG.pending=true; rgPaint(); rgPaintModal();
  return new Promise(function(resolve){
    rgPost('use',{token:RG.token,uid:uid,sell:true},function(err,d){
      RG.pending=false;
      if(err){ rgMsg(String(err.error||err),true); rgPaint(); rgPaintModal(); resolve(true); return; }
      if(d.state&&d.state.token!==RG.token){ rgPaint(); rgPaintModal(); resolve(true); return; }
      RG.st=d.state;
      if(d.shop) RG.shop=d.shop;
      RG.modal=null; RG.consUid=null;
      rgSave(); rgPaint();
      var det=d.detail||{};
      rgMsg('已卖出 '+(d.sold?d.sold.name:'消耗品')+' · +$'+(det.gain||0));
      resolve(true);
    });
  });
}
function rgStartUse(uid){
  var c=rgConsByUid(uid);
  if(!c||RG.pending||RG.anim) return;
  if(rgConsIsTarget(c)){
    if(!RG.st||RG.st.phase!=='blind'){
      rgMsg('目标类消耗品只能在盲注阶段使用',true); return;
    }
    var max=(c.param&&c.param.max)||3;
    RG.modal=null; RG.consUid=null; RG.sel=[]; RG.bubble=null; rgTipHide();
    RG.useMode={uid:c.uid,max:max,name:c.name,effect:c.effect};
    rgPaint();
    rgMsg('');
    document.querySelector('#rgHand [data-rgk]')?.focus({preventScroll:true});
    return;
  }
  if(RG_BLIND_FX.indexOf(c.effect)>=0&&(!RG.st||RG.st.phase!=='blind')){
    rgMsg('这张幻灵只能在盲注阶段使用',true); return;
  }
  RG.modal=null; RG.consUid=null;
  rgUseConsumable(c.uid,null);
}
function rgUseConfirm(){
  if(!RG.useMode||!RG.sel.length||RG.pending||RG.anim) return;
  var uid=RG.useMode.uid;
  var cards=rgSelIdxs();                       /* 手牌下标，升序 = 服务端口径 */
  rgUseConsumable(uid,cards);
}
function rgUseCancel(){
  if(RG.pending||RG.anim) return;
  RG.useMode=null; RG.sel=[];
  rgMsg('');
  rgPaint();
}
function rgOpenPack(items){
  if(!RG.st) return;
  var sh=RG.shop||{};
  var arr=items||sh.pendingPack||[];
  if(!arr.length) return;
  /* P10a：槽满不再拦弹层——选包界面的「跳过这包」槽满也能用（Red Card）。
     PC：choose/包名随 shop 下发（Mega 选 2 走多选确认）。 */
  var kind0=(arr[0]||{}).kind;
  if(kind0!=='joker'&&kind0!=='card'
     &&(RG.st.consumables||[]).length>=(Number(RG.st.consCap)||2))
    rgMsg('消耗品槽已满：可以跳过这包，或先用掉一张再回来选',true);
  if(kind0==='joker'&&(RG.st.jokers||[]).length>=(Number(RG.st.jokerCap)||5))
    rgMsg('小丑槽已满：可以跳过这包，或先卖掉一张',true);
  RG.pack=arr.slice();
  RG.packChoose=Number(sh.pendingPackChoose)||1;
  RG.packName=sh.pendingPackName||'';
  RG.packSel=[];
  rgPaintModal();
}
/* 2026-11-16 决策权批：花钱换一个 Boss 词条（盲掷——换完立刻显示新词条，
   不满意可以再花一次，价格递增）。门禁在服务端，st.bossReroll.can 只是展示口径。 */
function rgRerollBoss(){
  if(RG.pending||RG.anim||!RG.st) return;
  /* 2026-11-17 用户拍板：只能在进 Boss 关之前换（商店里换的是**预告** bossNext）。
     关内换会留下旧词条定格的 手数/弃牌/发牌，两个词条都生效。 */
  if(RG.st.phase!=='shop'){ rgMsg('Boss 词条只能在进关前换（商店里）',true); return; }
  var rr=RG.st.bossReroll||{};
  if(!rr.can){ rgMsg('现在不能重骰：商店里要有下一关的 Boss 预告，且本 Ante 还有次数',true); return; }
  RG.pending=true;
  Array.prototype.forEach.call(document.querySelectorAll('[data-rgact="reroll_boss"]'),
    function(b){ b.disabled=true; });
  rgPost('reroll_boss',{token:RG.token},function(err,d){
    RG.pending=false;
    if(err){ rgMsg(String(err.error||err),true); rgPaint(); return; }
    RG.st=d.state;
    if(d.state&&d.state.shop) RG.shop=d.state.shop;
    var left=((d.state&&d.state.bossReroll)||{}).left||0;
    var nb=(d.state&&(d.state.bossNext||d.state.boss))||{};
    rgMsg('换了个 Boss：'+(nb.name||'')+'（本 Ante 还能换 '+left+' 次）');
    rgPaint();
  });
}
function rgSkipPack(){
  if(RG.pending||RG.anim||!RG.pack) return;
  RG.pending=true;
  Array.prototype.forEach.call(
    document.querySelectorAll('#rgModalHost [data-rgpack],#rgModalHost [data-rgact="packskip"],#rgModalHost [data-rgact="packtake"]'),
    function(b){ b.disabled=true; });
  var skipped=RG.pack.length;
  rgPost('open_pack',{token:RG.token,skip:true},function(err,d){
    RG.pending=false;
    if(err){ rgMsg(String(err.error||err),true); rgPaintModal(); return; }
    if(d.state&&d.state.token!==RG.token){ rgPaintModal(); return; }
    RG.pack=null; RG.packSel=[]; RG.st=d.state;
    if(d.shop) RG.shop=d.shop;
    rgSave(); rgPaint();
    rgMsg('跳过补充包'+(skipped?'（'+skipped+' 张没拿）':'')+'：Red Card 会记一次');
  });
}
function rgChoosePack(i){
  if(RG.pending||RG.anim||!RG.pack) return;
  RG.pending=true;
  var btns=document.querySelectorAll('#rgModalHost [data-rgpack],#rgModalHost [data-rgact="packskip"],#rgModalHost [data-rgact="packtake"]');
  Array.prototype.forEach.call(btns,function(b){ b.disabled=true; });
  rgPost('open_pack',{token:RG.token,arg:i},function(err,d){
    RG.pending=false;
    if(err){ rgMsg(String(err.error||err),true); rgPaintModal(); return; }
    if(d.state&&d.state.token!==RG.token) return;
    RG.pack=null; RG.packSel=[]; RG.st=d.state;
    if(d.shop) RG.shop=d.shop;
    rgSave(); rgPaint();
    var pk=(d.picked&&d.picked[0])||null;
    rgMsg('补充包拿到：'+(pk?pk.name:'消耗品')+(pk&&pk.kind==='card'?'（已加入牌组）':''));
  });
}
/* PC Mega 选 2：多选模式——点卡 toggle，确认按钮统一下单（arg=下标数组） */
function rgPackToggle(i){
  if(RG.pending||RG.anim||!RG.pack) return;
  var idx=(RG.packSel||[]).indexOf(i);
  if(idx>=0) RG.packSel.splice(idx,1);
  else {
    var maxN=rgPackItemMax({choose:Number(RG.packChoose)||1,
                            kind:((RG.pack[0]||{}).kind),items:RG.pack});
    if((RG.packSel||[]).length>=maxN){
      rgMsg('最多选 '+maxN+' 张：槽位不够就先拿现有的，或跳过剩下的',true);
      return;
    }
    RG.packSel=(RG.packSel||[]).concat([i]);
  }
  rgPaintModal();
}
function rgPackTake(){
  if(RG.pending||RG.anim||!RG.pack||!(RG.packSel||[]).length) return;
  RG.pending=true;
  var choose=Number(RG.packChoose)||1;
  var btns=document.querySelectorAll('#rgModalHost [data-rgpack],#rgModalHost [data-rgact="packskip"],#rgModalHost [data-rgact="packtake"]');
  Array.prototype.forEach.call(btns,function(b){ b.disabled=true; });
  rgPost('open_pack',{token:RG.token,arg:RG.packSel.slice().sort(function(a,b){return a-b;})},function(err,d){
    RG.pending=false;
    if(err){ rgMsg(String(err.error||err),true); rgPaintModal(); return; }
    if(d.state&&d.state.token!==RG.token) return;
    var n=(d.picked&&d.picked.length)||0;
    RG.pack=null; RG.packSel=[]; RG.st=d.state;
    if(d.shop) RG.shop=d.shop;
    rgSave(); rgPaint();
    rgMsg('补充包拿到 '+n+' 张'+(n<choose?'（没拿满按跳包计）':''));
  });
}

function rgShopAct(action,arg,anchor,confirmed){
  if(RG.pending||!RG.st) return;
  /* 2026-11-19 用户拍板：卖小丑要二次确认（跳关同款），手机误触卖掉是永久损失。
     确认弹窗只拦一次；确认后走 confirmed 分支直接执行，避免递归再弹。 */
  if(action==='sell'&&!confirmed){
    var sold=(RG.st.jokers||[]).filter(function(x){ return String(x.uid)===String(arg); })[0];
    if(sold){
      var price=Number(sold.sellV)||1;
      confirmAction({
        title:'卖掉「'+sold.name+'」？',
        body:'卖出后获得 $'+price+'。这张小丑会永久离开本局，不能撤销。',
        okText:'卖掉并 +$'+price, cancelText:'先留着', danger:true,
        onConfirm:function(){ return rgShopActNow(action,arg,anchor); }
      });
      return;
    }
  }
  return rgShopActNow(action,arg,anchor);
}
function rgShopActNow(action,arg,anchor){
  /* sell 在**盲注关内**也放行：Verdant Leaf 的「卖 1 张小丑解除全牌削弱」按钮就
     画在关内小丑槽上，服务端 shop_action 的 sell 分支本来就允许 blind
     （B8 口径）。旧守卫只认 phase==='shop'，于是按钮在、点了没反应
     —— 2026-11-18 玩家实报「卖不了小丑牌，点卖没用」。 */
  if(RG.st.phase!=='shop' && !(action==='sell'&&RG.st.phase==='blind')) return;
  var fx=RG_SHOPFX;
  fx.action=action; fx.arg=arg;
  fx.prevMoney=RG.st.money;
  fx.prevUids=(RG.st.jokers||[]).map(function(j){ return String(j.uid); });
  /* 幽灵卡内容：买入取整张商品卡，卖出取被卖的小丑卡 */
  var src=anchor||null;
  if(action==='buy'&&anchor) src=anchor.closest('.rg2-shopcard')||anchor;
  if(action==='sell'&&anchor){
    var sl=anchor.closest('[data-rjslot]');
    src=(sl&&sl.querySelector('.rg-joker'))||anchor;
  }
  fx.ghost=src?src.innerHTML:'';
  fx.ghostRect=src?src.getBoundingClientRect():null;
  /* pending 不整块重建：保留点击元素身份，按钮按下态与幽灵起点都不丢 */
  RG.pending=true;
  if(anchor){ anchor.classList.add('rg2-act-pulse'); }
  Array.prototype.forEach.call(
    document.querySelectorAll('#rgHost [data-rgact],#rgHost [data-rgup]'),
    function(b){ b.disabled=true; });
  var prev=RG.st;
  return new Promise(function(resolve){
  rgPost('shop',{token:RG.token,action:action,arg:arg||null},function(err,d){
    RG.pending=false;
    if(err){ rgMsg(String(err.error||err),true); rgPaint(); resolve(true); return; }
    RG.st=d.state;
    RG.shop=(action==='next')?null:(d.shop||RG.shop);           /* next = 离店（B.7.4）；sell 留在店 */
    if(action==='buy_pack'){
      RG.pack=(d.pack||null);                                   /* P7-3：买后弹选包 */
      RG.packChoose=Number(d.packChoose)||1;                    /* PC：Mega 选 2 */
      RG.packName=((RG.shop||{}).pendingPackName)||'';
      RG.packSel=[];
    }
    if(action==='buy'&&(d.state.jokers||[]).length>fx.prevUids.length)
      RG.dexData=null;                                          /* 买过即解锁：下次开图鉴重拉 */
    rgMsg('');
    rgSave(); rgPaint();
    rgShopFxPlay(action,arg);
    if(action==='next'){
      if(d.gain!=null) toastGrant(d.gain,'肉鸽牌局');
      /* 三章通关 → 无尽层金色横幅（A14） */
      if(prev.ante===3&&d.state.endless) rgBanner('三章通关 · 无尽层基数 ×2.5',true);
      else if(d.state.endless) rgBanner('无尽层 +1 · 基数 ×2.5',true);
      var m=$('rgMoney');
      if(m&&!rgReduce()){ m.classList.remove('rg-pop'); void m.offsetWidth; m.classList.add('rg-pop'); }
    }
    resolve(true);
  });
  });
}

/* ---------- 事件委托（一个监听管全部：手牌 / 小丑气泡 / 按钮 / 升级行） ---------- */
/* ---------- 小丑效果提示框（P6.6）：body 级 fixed、z-index 90 全站置顶 ----------
 * 悬浮（hover:hover 设备）与点击/点按同效果：mouseover 即时显示（不钉住，移开即隐），
 * 点击钉住（再点同一张或点空白处收起）。脱离槽内渲染层，不再被手牌区/预览行遮挡。 */
function rgTipEl(){
  var tip=document.getElementById('rgTip');
  if(!tip){ tip=document.createElement('div'); tip.id='rgTip'; tip.className='rg-tip';
    tip.setAttribute('role','status'); document.body.appendChild(tip); }
  return tip;
}
function rgTipContent(uid){
  if(!RG.st) return null;
  var j=null;
  for(var i=0;i<RG.st.jokers.length;i++) if(String(RG.st.jokers[i].uid)===String(uid)){ j=RG.st.jokers[i]; break; }
  if(!j) return null;
  var rar=rgRarity(j), counter=rgJokerCounter(j,RG.st), tgt=rgJokerTarget(j,RG.st);
  return '<b>'+esc(j.name)+'</b>'
    +'<span class="rg2-tiprar '+rgRarityCls(j)+'">'+RG_RARITY[rar].en+' · '+RG_RARITY[rar].cn+'</span>'
    +'<span>'+esc(j.desc)+'</span>'
    +rgStkTipHtml(j)
    +(tgt?('<span class="rg2-tiptgt">'+esc(tgt.line)+'</span>'):'')
    +(counter?('<span class="rg2-tipcount">'+counter+'</span>'):'');
}
/* S1 贴纸提示（永恒/易逝/租借）：slot 实例的 stk/pr 服务端权威，易逝带剩余回合 */
var RG_STK_TXT={eternal:'永恒 · 不能卖不能毁',perishable:'易逝 · 每关 -1 倒计时',rental:'租借 · 每关结束 -$3'};
function rgStkTipHtml(j){
  var stks=(j&&j.stk)||[];
  if(!stks.length) return '';
  var bits=stks.map(function(s){
    var t=RG_STK_TXT[s]||s;
    if(s==='perishable') t+='：'+((Number(j.pr)||0)>0?('还剩 '+j.pr+' 回合'):'已失效');
    return t;
  });
  return '<span class="rg2-tipstk">'+esc(bits.join(' · '))+'</span>';
}
function rgTipShow(uid, anchor){
  var j=null, i;
  if(RG.st) for(i=0;i<RG.st.jokers.length;i++) if(String(RG.st.jokers[i].uid)===String(uid)){ j=RG.st.jokers[i]; break; }
  /* P6.9 兜底：uid 形状不一致（数字/字符串/转义）时按槽位下标取，
     避免「明明有卡却什么都不弹」。PC 悬浮另有纯 CSS 气泡，这里管点击钉住。 */
  if(!j&&anchor){
    var slot=anchor.closest?anchor.closest('[data-rjslot]'):null;
    if(slot&&RG.st) j=RG.st.jokers[Number(slot.getAttribute('data-rjslot'))]||null;
  }
  if(!j){ rgTipHide(); return; }
  /* B8 Amber Acorn：面朝下的小丑弹「卡背」提示（身份隐藏，卖/移动照常） */
  if(j.fd){
    rgTipShowHtml('<b>面朝下的小丑</b><span>被 Amber Acorn 翻面了——效果照常生效，'
      +'靠触发动画认牌；可以移动或卖掉（卖价盲卖）。</span>', anchor);
    return;
  }
  var rar=rgRarity(j), counter=rgJokerCounter(j,RG.st), tgt=rgJokerTarget(j,RG.st);
  rgTipShowHtml('<b>'+esc(j.name)+'</b>'
    +'<span class="rg2-tiprar '+rgRarityCls(j)+'">'+RG_RARITY[rar].en+' · '+RG_RARITY[rar].cn+'</span>'
    +'<span>'+esc(j.desc||'')+'</span>'
    +rgStkTipHtml(j)
    +(tgt?('<span class="rg2-tiptgt">'+esc(tgt.line)+'</span>'):'')
    +(counter?('<span class="rg2-tipcount">'+counter+'</span>'):''), anchor);
}
var _rgTipAnchor=null;
/* T5（2026-11-14 用户拍板「提示框跟着卡的倾斜走」）：读锚点卡 .rg2-slot 的
   --rot 变量（rg2Fan 内联写入），缺了再从 computed transform 矩阵解析角度。 */
function rgSlotRot(anchor){
  var slot=anchor&&anchor.closest?anchor.closest('.rg2-slot'):null;
  if(!slot) return 0;
  var v=(slot.style&&slot.style.getPropertyValue&&slot.style.getPropertyValue('--rot'))||'';
  if(!v) v=getComputedStyle(slot).getPropertyValue('--rot')||'';
  var m=String(v).match(/(-?\d+(?:\.\d+)?)/);
  if(m) return parseFloat(m[1]);
  var tr=getComputedStyle(slot).transform;
  if(tr&&tr.indexOf('matrix')===0){
    var p=tr.slice(7,tr.length-1).split(',');
    var a=parseFloat(p[0]), b=parseFloat(p[1]);
    if(!isNaN(a)&&!isNaN(b)) return Math.round(Math.atan2(b,a)*180/Math.PI*100)/100;
  }
  return 0;
}
var _rgTipRot=null;                 /* null = 通用下方定位；数字 = 手牌卡模式（随卡倾斜） */
function rgTipRepos(){
  if(!_rgTipAnchor||!document.body.contains(_rgTipAnchor)){ rgTipHide(); return; }
  var tip=document.getElementById('rgTip');
  if(!tip||tip.style.display==='none') return;
  var r=_rgTipAnchor.getBoundingClientRect();
  if(r.width===0&&r.height===0){ rgTipHide(); return; }   /* 锚点失联（重渲染/滚出） */
  if(_rgTipRot!=null){ rgTipPlaceCard(r,tip); return; }
  var w=tip.offsetWidth, h=tip.offsetHeight;
  var top=r.bottom+8;
  if(top+h>window.innerHeight-8) top=r.top-h-8;
  top=Math.max(8, Math.min(top, window.innerHeight-h-8));  /* P6.8：两轴全域夹紧，绝不出屏 */
  var left=Math.max(8, Math.min(r.left, window.innerWidth-w-8));
  tip.style.left=left+'px'; tip.style.top=top+'px';
}
/* T5：手牌提示置于卡片正上方（top=r.top-tip高-8 优先，放不下才下方），
   旋转后的包围盒用 getBoundingClientRect 全域夹紧（P6.8 口径沿用） */
function rgTipPlaceCard(r,tip){
  var w=tip.offsetWidth, h=tip.offsetHeight;
  var left=r.left+r.width/2-w/2;
  var top=r.top-h-8;
  if(top<8) top=r.bottom+8;
  tip.style.left=Math.round(left)+'px';
  tip.style.top=Math.round(top)+'px';
  var bb=tip.getBoundingClientRect(), dx=0, dy=0;
  if(bb.left<8) dx=8-bb.left;
  else if(bb.right>window.innerWidth-8) dx=window.innerWidth-8-bb.right;
  if(bb.top<8) dy=8-bb.top;
  else if(bb.bottom>window.innerHeight-8) dy=window.innerHeight-8-bb.bottom;
  if(dx) tip.style.left=Math.round(parseFloat(tip.style.left)+dx)+'px';
  if(dy) tip.style.top=Math.round(parseFloat(tip.style.top)+dy)+'px';
}
/* 手牌悬浮提示：顶部 + 随卡倾斜（小丑提示走 rgTipShowHtml 保持下方不倾斜不动） */
function rgTipShowCard(txt, anchor){
  var tip=rgTipEl();
  tip.innerHTML='<span>'+esc(txt)+'</span>';
  var r=anchor.getBoundingClientRect();
  if(r.width===0&&r.height===0){ rgTipHide(); return; }    /* 失联锚点不显示 */
  _rgTipAnchor=anchor;
  var deg=rgSlotRot(anchor);
  _rgTipRot=deg||null;
  tip.style.transform=deg?('rotate('+deg+'deg)'):'none';
  tip.style.visibility='hidden'; tip.style.display='block';
  rgTipRepos();
  tip.style.visibility='visible';
  /* 显示期间跟随滚动/缩放重新夹紧（一次性挂载，hide 时摘除） */
  if(!_rgTipScrollOn){
    _rgTipScrollOn=true;
    window.addEventListener('scroll', rgTipRepos, true);
    window.addEventListener('resize', rgTipRepos);
  }
}
function rgTipShowHtml(html, anchor){
  var tip=rgTipEl();
  tip.innerHTML=html;
  var r=anchor.getBoundingClientRect();
  if(r.width===0&&r.height===0){ rgTipHide(); return; }    /* 失联锚点不显示 */
  _rgTipAnchor=anchor;
  _rgTipRot=null;                             /* 小丑提示不倾斜、走下方定位（T5） */
  tip.style.transform='none';
  tip.style.visibility='hidden'; tip.style.display='block';
  rgTipRepos();
  tip.style.visibility='visible';
  /* 显示期间跟随滚动/缩放重新夹紧（一次性挂载，hide 时摘除） */
  if(!_rgTipScrollOn){
    _rgTipScrollOn=true;
    window.addEventListener('scroll', rgTipRepos, true);
    window.addEventListener('resize', rgTipRepos);
  }
}
var _rgTipScrollOn=false;
function rgTipHide(){
  _rgTipAnchor=null;
  _rgTipRot=null;
  var tip=document.getElementById('rgTip');
  if(tip){ tip.style.display='none'; tip.style.transform='none'; }
}
function rgTipToggle(uid, anchor){
  if(RG.bubble===uid){ RG.bubble=null; rgTipHide(); }
  else { RG.bubble=uid; rgTipShow(uid, anchor); }
}
var _rgHoverDev=(window.matchMedia&&window.matchMedia('(hover:hover)').matches);
document.addEventListener('mouseover',function(e){
  if(S.view!=='rogue'||!e.target||!e.target.closest) return;
  /* P7-1 标签：PC 悬浮即出效果气泡（点击钉住走 click 委托） */
  var tbh=e.target.closest('[data-rgtag]');
  if(tbh){
    if(_rgHoverDev&&!RG.bubble){
      var ti=Number(tbh.getAttribute('data-rgtag')), ttag=rgTagAt(ti);
      if(ttag) rgTipShowHtml(rgTagTipHtml(ttag),tbh);
    }
    return;
  }
  /* Voucher 信物：同款气泡（悬浮即时，点击钉住） */
  var vbh=e.target.closest('[data-rgvouch]');
  if(vbh){
    if(_rgHoverDev&&!RG.bubble){
      var vi=Number(vbh.getAttribute('data-rgvouch')), vch=rgVoucherAt(vi);
      if(vch) rgTipShowHtml(rgVoucherTipHtml(vch),vbh);
    }
    return;
  }
  /* 小丑的介绍文字改由纯 CSS 气泡负责（.rg2-jdesc，@media(hover:hover)）——
     不依赖模块级 hover 探测/uid 匹配，PC 悬浮必出；点击/点按仍走下面的
     rgTipToggle 钉住框，手机也能看。两者不再互相抢。 */
  if(e.target.closest('[data-rgj]')) return;
  /* P6.7 #1 + T5（2026-11-14 用户拍板）：手牌悬浮提示只保留一款——body 级置顶框，
     置于卡片正上方并随卡的倾斜角旋转（原 ::after 被手牌滚动容器裁切，废弃）。 */
  if(!_rgHoverDev) return;
  var kc=e.target.closest('[data-rgk]');
  if(kc&&!kc.disabled&&RG.st&&RG.st.phase==='blind'){
    var tipAttr=kc.getAttribute('data-tip');
    if(tipAttr) rgTipShowCard(tipAttr, kc);
    return;
  }
  if(RG.bubble) return;                      /* 钉住中的不受悬浮移开影响 */
  rgTipHide();
});

document.addEventListener('toggle',function(e){
  var d=e.target;
  if(d&&d.matches&&d.matches('[data-rgrunconf]')) RG.runConfOpen=!!d.open;
},true);
document.addEventListener('click',function(e){
  if(S.view!=='rogue'||!e.target||!e.target.closest) return;
  /* 弹层：backdrop 点击关闭（inner 卡不带 data-rgclose，事件不会冒泡到这里误关） */
  if(e.target.closest&&e.target.closest('[data-rgclose="1"]')){
    if(RG.tagReveal){ RG.tagReveal=null; rgPaintModal(); return; }
    if(e.target.closest('.rg-modal-card')){
      /* 卡内点击：具体控件（关闭/牌型行/使用/补充包）交给下方 handler，
         空白处无操作——否则任何卡内点击都会先命中这里把弹层关掉 */
      if(!e.target.closest('[data-rgact],[data-rgtype],[data-rgpack],[data-rgdex],[data-rgdextab],[data-rgdeck],[data-rgch],[data-rgstake],[data-rgcc],[data-rgccsp],[data-rghlcard],[data-rghljoker]')) return;
    } else {
      if(RG.pack){ RG.pack=null; RG.packSel=[]; rgPaintModal(); return; }   /* 关掉也保留待选包 */
      RG.ccTmp=null;                           /* CC 弹层：未确认的选择即弃 */
      RG.modal=null; rgPaintModal(); return;
    }
  }
  var dt=e.target.closest('[data-rgdextab]');
  if(dt){
    RG.dexTab=dt.getAttribute('data-rgdextab')||'jokers';
    rgPaintDex(); return;
  }
  var df=e.target.closest('[data-rgdex]');
  if(df){ RG.dexFilter=df.getAttribute('data-rgdex')||'all'; rgPaintModal(); return; }
  var pk=e.target.closest('[data-rgpack]');
  if(pk){
    var pi=Number(pk.getAttribute('data-rgpack'));
    if((Number(RG.packChoose)||1)>1) rgPackToggle(pi);   /* PC Mega：多选 toggle */
    else rgChoosePack(pi);
    return;
  }
  var tb=e.target.closest('[data-rgtag]');
  if(tb){                                       /* P7-1 标签：点按钉住效果气泡 */
    var ti=Number(tb.getAttribute('data-rgtag')), ttag=rgTagAt(ti);
    if(ttag){
      if(RG.bubble==='tag:'+ti){ RG.bubble=null; rgTipHide(); }
      else { RG.bubble='tag:'+ti; rgTipShowHtml(rgTagTipHtml(ttag),tb); }
    }
    return;
  }
  var vb=e.target.closest('[data-rgvouch]');
  if(vb){                                       /* Voucher 信物：点按钉住效果气泡 */
    var vi2=Number(vb.getAttribute('data-rgvouch')), vchd=rgVoucherAt(vi2);
    if(vchd){
      if(RG.bubble==='vouch:'+vi2){ RG.bubble=null; rgTipHide(); }
      else { RG.bubble='vouch:'+vi2; rgTipShowHtml(rgVoucherTipHtml(vchd),vb); }
    }
    return;
  }
  var trow=e.target.closest('[data-rgtype]');
  if(trow){                                   /* 牌型行点开说明+示例牌（P6-2） */
    var tt=trow.getAttribute('data-rgtype');
    RG.typeOpen=(RG.typeOpen===tt)?null:tt;
    rgPaintModal();
    return;
  }
  var jm=e.target.closest('[data-rgmove]');
  if(jm&&!jm.disabled){
    var mf=Number(jm.getAttribute('data-rgmove')), md=Number(jm.getAttribute('data-rgdir'));
    var mt=mf+md;
    if(RG.st&&mt>=0&&mt<RG.st.jokers.length){
      RG.pending=true; rgPaint();
      rgPost('reorder',{token:RG.token,from:mf,to:mt},function(err,d){
        RG.pending=false;
        if(err){ rgMsg(String(err.error||err),true); rgPaint(); return; }
        RG.st=d.state; RG.shop=d.shop||RG.shop;
        rgMsg(''); rgSave(); rgPaint();
      });
    }
    return;
  }
  var jb=e.target.closest('[data-rgj]');
  if(jb){
    rgTipToggle(jb.getAttribute('data-rgj'), jb);
    return;
  }
  var cb=e.target.closest('[data-rgc]');        /* P7-3 消耗品：点开详情 */
  if(cb){
    RG.consUid=cb.getAttribute('data-rgc');
    RG.modal='cons';
    rgPaintModal();
    return;
  }
  if(RG.bubble){ RG.bubble=null; rgTipHide(); }
  var card=e.target.closest('[data-rgk]');
  if(card&&!card.disabled&&!RG.pending&&!RG.anim&&RG.st&&RG.st.phase==='blind'){
    var k=Number(card.getAttribute('data-rgk')), i=RG.sel.indexOf(k);
    var cap=RG.useMode?RG.useMode.max:5;
    var bellK=(!RG.useMode)?rgBellIdx(RG.st):-1;
    if(i>=0&&k===bellK){                        /* B8：铃牌强制选中，点它不取消 */
      rgMsg('这张牌被铃强制选中，不能取消');
    } else if(i>=0){
      RG.sel.splice(i,1);                       /* 再点已选卡即取消（B.3.1） */
    } else if(RG.sel.length<cap){
      RG.sel.push(k);
    } else {
      rgMsg(RG.useMode?('这张塔罗最多选 '+cap+' 张'):'一手最多出 5 张',true);
      return;
    }
    RG.bubble=null; rgTipHide();
    if(RG.useMode){
      RG.useMode.error='';
      rgPaint();
      document.querySelector('#rgHand [data-rgk="'+k+'"]').focus({preventScroll:true});
      return;
    }
    /* P6.7 #4：原地 toggle class（整块重建会丢元素身份，CSS 过渡无从播起）；
       抬升/压暗/蓝环全由 .rg2-card.sel 与 :has 规则驱动，这里只翻类 + 刷计分区 */
    card.classList.toggle('sel', RG.sel.indexOf(k)>=0);
    card.setAttribute('aria-pressed', RG.sel.indexOf(k)>=0 ? 'true' : 'false');
    rgPaintCalc();
    /* P7-2：词条拒绝组合（The Eye/Mouth/Psychic）选中即报 rgMsg + 出牌按钮置灰
       + 预览 chip 原地换成拒绝文案（rgPaint 只在整卡重绘时算 blk，这里补齐） */
    var blk=rg2Blocked();
    var note=$('rgActionNote');
    note.textContent=blk||'';
    note.hidden=!blk;
    rgMsg('');
    var playedEl=$('rgPlayed');
    if(playedEl&&!RG.anim&&!RG.played) playedEl.innerHTML=rgPvChipHtml();
    var pb=document.querySelector('#view-rogue [data-rgact="play"]');
    if(pb) pb.disabled=!RG.sel.length||RG.st.hands<=0||RG.pending||RG.anim||!!blk;
    var db=document.querySelector('#view-rogue [data-rgact="discard"]');
    if(db) db.disabled=!RG.sel.length||RG.st.discards<=0||RG.pending||RG.anim;
    card.focus({preventScroll:true});
    return;
  }
  var up=e.target.closest('[data-rgup]');
  if(up&&!up.disabled){ rgShopAct('upgrade',up.getAttribute('data-rgup'),up); return; }
  /* P11：商品描述 2 行截断，触屏没有 hover——点卡片空白处就地展开全文，
     再点收起。零请求、不改布局外其它状态；卡片内按钮走下面的 data-rgact。 */
  var shopCard=e.target.closest('.rg2-shopcard[data-rgid]');
  if(shopCard&&!e.target.closest('[data-rgact]')){
    shopCard.classList.toggle('expanded'); return;
  }
  /* 肉鸽排行榜：tab 切换 / 点击最高伤害行看构筑 / 我的最佳一手 */
  var lbt=e.target.closest('[data-rglbtab]');
  if(lbt){ rgSetLbTab(lbt.getAttribute('data-rglbtab')); return; }
  var myhl=e.target.closest('[data-rgmyhl]');
  if(myhl){
    var me=RG.dexData&&RG.dexData.me;
    if(me&&me.bestHandHl){
      rgHlOpen({name:(S.PASS&&S.PASS.name)||'我',hl:me.bestHandHl});
    }
    return;
  }
  var hlr=e.target.closest('[data-rghl]');
  if(hlr&&!hlr.disabled){
    var hrows=RG.lbCache.hand||[];
    var hrow=hrows[Number(hlr.getAttribute('data-rghl'))];
    if(hrow) rgHlOpen(hrow);
    return;
  }
  /* 精彩一手：点牌/点小丑开详情浮层，点遮罩或关闭收起 */
  var hlcl=e.target.closest('[data-rghldclose]');
  if(hlcl){ rgHlDetailClose(); return; }
  var hlj=e.target.closest('[data-rghljoker]');
  if(hlj){ rgHlDetailOpen('joker',hlj.getAttribute('data-rghljoker')); return; }
  var hlc=e.target.closest('[data-rghlcard]');
  if(hlc){ rgHlDetailOpen('card',hlc.getAttribute('data-rghlcard')); return; }
  /* 牌组选择弹层：点卡即选（与补充包 3 选 1 同手感），关闭弹层回开局页 */
  var dk=e.target.closest('[data-rgdeck]');
  if(dk&&!RG.pending&&!RG.anim){
    RG.deckSel=dk.getAttribute('data-rgdeck')||'normal';
    try{ localStorage.setItem('gq-rogue-deck',RG.deckSel); }catch(e2){}
    RG.modal=null; RG.consUid=null;
    if(RG.st) rgPaint(); else rgPaintHome();
    return;
  }
  /* 赌注难度弹层：同款点卡即选（S1） */
  var sk=e.target.closest('[data-rgstake]');
  if(sk&&!RG.pending&&!RG.anim){
    RG.stakeSel=sk.getAttribute('data-rgstake')||'white';
    try{ localStorage.setItem('gq-rogue-stake',RG.stakeSel); }catch(e2){}
    RG.modal=null; RG.consUid=null;
    if(RG.st) rgPaint(); else rgPaintHome();
    return;
  }
  /* 挑战选择弹层：同款点卡即选（C1，data-rgch="" = 不用挑战） */
  var chx=e.target.closest('[data-rgch]');
  if(chx&&!RG.pending&&!RG.anim){
    RG.challengeSel=chx.getAttribute('data-rgch')||'';
    try{ localStorage.setItem('gq-rogue-challenge',RG.challengeSel); }catch(e2){}
    RG.modal=null; RG.consUid=null;
    if(RG.st) rgPaint(); else rgPaintHome();
    return;
  }
  /* 危机合约弹层：点卡 toggle（工作副本 RG.ccTmp），专精 chips 单选 */
  var ccx=e.target.closest('[data-rgcc]');
  if(ccx&&!RG.pending&&!RG.anim){
    rgCCToggle(ccx.getAttribute('data-rgcc')||'');
    return;
  }
  var csx=e.target.closest('[data-rgccsp]');
  if(csx&&RG.ccTmp&&!RG.pending&&!RG.anim){
    RG.ccTmp.specialty=csx.getAttribute('data-rgccsp')||'';
    rgPaintCC();
    return;
  }
  var b=e.target.closest('[data-rgact]');
  if(!b||b.disabled||RG.pending||RG.anim) return;
  var act=b.getAttribute('data-rgact');
  if(act==='jorder'){ rgOpenJokerOrder(b); return; }
  if(act==='cashgo'){ rgCashGo(); return; }     /* T4 提现屏：count-up 后进商店 */
  if(act==='usecons'){ rgStartUse(b.getAttribute('data-rgarg')); return; }
  if(act==='sellcons'){ rgSellConsumable(b.getAttribute('data-rgarg')); return; }
  if(act==='useconfirm'){ rgUseConfirm(); return; }
  if(act==='usecancel'){ rgUseCancel(); return; }
  if(act==='openpack'){ rgOpenPack(); return; }
  if(act==='packskip'){ rgSkipPack(); return; }
  if(act==='packtake'){ rgPackTake(); return; }
  if(act==='railfold'){
    var box=document.getElementById('rgRailMore');
    if(box){
      var folded=box.classList.toggle('folded');
      var hd=box.querySelector('.rg2-rail-morehead');
      if(hd) hd.setAttribute('aria-expanded',folded?'false':'true');
      var sp=box.querySelector('.rg2-rail-morehead span');
      if(sp) sp.textContent=folded?'展开 ▾':'收起 ▴';
    }
    return;
  }
  if(act==='ccclear'){ RG.ccTmp={debuffs:[],buffs:[],specialty:''}; RG.ccTab='debuff'; rgPaintCC(); return; }
  if(act==='cctab'){ RG.ccTab=(b.getAttribute('data-rgarg')==='buff')?'buff':'debuff'; rgPaintCC(); return; }
  if(act==='rules'){ RG.rulesOpen=!RG.rulesOpen; rgPaintHome(); return; }
  if(act==='deckpick'){ RG.modal='decks'; rgLoadDecks(); rgPaintModal(); return; }
  if(act==='stakepick'){ RG.modal='stakes'; rgLoadStakes(); rgPaintModal(); return; }
  if(act==='challengepick'){ RG.modal='challenges'; rgLoadChallenges(); rgPaintModal(); return; }
  if(act==='ccpick'){
    if(RG.challengeSel){ rgMsg('挑战局不能选危机合约',true); return; }
    RG.modal='cc';
    RG.ccTmp={debuffs:(RG.ccSel.debuffs||[]).slice(),buffs:(RG.ccSel.buffs||[]).slice(),
              specialty:RG.ccSel.specialty||''};
    rgLoadCC();                                /* 列表在手时 rgPaintCC 由它触发 */
    if(RG.cc) rgPaintCC();
    return;
  }
  if(act==='ccdone'){
    var sel=RG.ccTmp;
    if(sel){
      var prob=rgCCProblem(sel);
      if(prob){ rgMsg(prob,true); return; }
      RG.ccSel={debuffs:(sel.debuffs||[]).slice(),buffs:(sel.buffs||[]).slice(),
                specialty:sel.specialty||''};
      try{ localStorage.setItem('gq-rogue-cc',JSON.stringify(RG.ccSel)); }catch(e2){}
    }
    RG.ccTmp=null; RG.modal=null;
    rgPaintModal();
    if(RG.st) rgPaint(); else rgPaintHome();
    return;
  }
  /* 道具商城弹层（ITEM）：itempick 开层，itembuy 购买（loading/禁用态在
     rgPaintItems），itemtake/itemuntake 改本地携带选择并回开局页。 */
  if(act==='itempick'){
    if(RG.challengeSel){ rgMsg('挑战局不能携带道具',true); return; }
    RG.modal='items';
    rgLoadItems();                             /* 列表在手时 rgPaintItems 由它触发 */
    if(RG.items) rgPaintItems();
    return;
  }
  if(act==='itembuy'){ rgItemBuy(b.getAttribute('data-rgarg')||''); return; }
  if(act==='itemtake'){
    var tid=String(b.getAttribute('data-rgarg')||'');
    if(rgItemById(tid)){
      RG.itemSel=tid;
      try{ localStorage.setItem('gq-rogue-item',RG.itemSel); }catch(e2){}
    }
    RG.modal=null;
    rgPaintModal();
    if(RG.st) rgPaint(); else rgPaintHome();
    return;
  }
  if(act==='itemuntake'){ rgItemUntake(false); return; }
  if(act==='copyhl'){ rgCopyHl(); return; }
  if(act==='skip') rgSkip();
  else if(act==='bossphase') rgBossPhaseGiveup();     /* v4 §9.3 放弃多阶段分段 */
  else if(act==='reroll_boss') rgRerollBoss();
  else if(act==='play') rgPlay();
  else if(act==='discard') rgDiscard();
  else if(act==='new') rgNew();
  else if(act==='lbhome') rgShowHome();
  else if(act==='concede') rgConcede();
  else if(act==='types'||act==='deckmx') rgOpenModal(act);   /* P6-2/P6-4 弹层 */
  else if(act==='dex') rgOpenDex();                          /* P6-3 收藏图鉴 */
  else if(act==='runconf') rgOpenModal('runconf');            /* 本局规则（赌注/挑战/合约/道具） */
  else if(act==='closemodal'){ RG.pack=null; RG.packSel=[]; RG.ccTmp=null; RG.modal=null; rgPaintModal(); }
  else if(act==='sort'){
    RG.sort=RG.sort==='rank'?'suit':'rank';     /* 纯前端排序，不影响服务端（B.2） */
    rgPaint();
  }
  else rgShopAct(act,b.getAttribute('data-rgarg'),b);
});


/* v2：键盘快捷键（低成本高收益，PC 端看参考图打牌顺手很多） */
document.addEventListener('keydown',function(e){
  if(S.view!=='rogue'||RG.pending||RG.anim||e.defaultPrevented) return;
  if(e.target instanceof Element&&e.target.closest('input,textarea,select,.ui-modal')) return;
  if(e.key==='Enter'&&e.target instanceof Element&&e.target.closest('[data-rgact="skip"],[data-rgact="jorder"]')) return;
  if(e.key==='Escape'&&RG.pack){ RG.pack=null; RG.packSel=[]; rgPaintModal(); return; }
  if(e.key==='Escape'&&RG.useMode){ rgUseCancel(); return; }
  if(e.key==='Escape'&&RG.modal){ RG.ccTmp=null; RG.modal=null; rgPaintModal(); return; }
  if(RG.modal||!RG.st||RG.st.phase!=='blind') return;
  var k=e.key;
  if(k>='1'&&k<='8'){
    var entries=rgHandEntries(), ent=entries[+k-1];
    if(!ent) return;
    var idx=ent.i, i=RG.sel.indexOf(idx);
    var cap=RG.useMode?RG.useMode.max:5;
    if(i>=0) RG.sel.splice(i,1);
    else if(RG.sel.length<cap) RG.sel.push(idx);
    else { rgMsg(RG.useMode?('这张塔罗最多选 '+cap+' 张'):'一手最多出 5 张',true); return; }
    rgPaint(); e.preventDefault(); return;
  }
  if(k==='Enter'){
    if(!RG.sel.length) return;
    e.preventDefault();
    if(RG.useMode) rgUseConfirm(); else rgPlay();
  }
  else if(k==='d'||k==='D'){ if(!RG.useMode&&RG.sel.length){ e.preventDefault(); rgDiscard(); } }
  else if(k==='s'||k==='S'){ RG.sort=RG.sort==='rank'?'suit':'rank'; rgPaint(); }
});

/* 视口变化时只重算尺寸，保留选牌和详情展开状态 */
window.addEventListener('resize',function(){
  if(S.view!=='rogue'||!RG.st) return;
  rgFitHand();
  rgFitAvail();
});

/* ---------- 进视图唯一入口（boot.js showView 调）----------
 * 断线恢复（B.3.5）：有 token 快照 → GET 一次性拉取，按 phase 整卡重建（数字直跳终值不播动画）；
 * 失败/过期 → 清快照回开局页。切走视图零请求（B.7.1，不做 soloAbandon）。 */
export function renderRogue(){
  rgFxClear();
  RG.tagReveal=null;
  document.body.classList.add('rg2-live');
  RG.lastDealKey=null;
  RG.played=null; RG.anim=false; RG.pending=false; RG.bubble=null; rgTipHide(); RG.upgOpen=true; RG.hold=null; RG.cashing=false;
  RG.playBase=null; RG.refMap=null;
  RG.bossTouched=false; RG.bossTouchDepth=0;    /* v4：重进视图重置「放弃阶段」可见性 */
  RG.modal=null; RG.typeOpen=null; RG.dexLoading=false;
  RG.useMode=null; RG.pack=null; RG.packSel=[]; RG.packChoose=1; RG.packName=''; RG.consUid=null;
  var panel=$('roguePanel');
  if(!panel) return;
  /* P6.7 #6：恢复/状态提示挪到面板底部，不再占顶部空间 */
  panel.innerHTML='<div id="rgHost"></div><div id="rgModalHost"></div>'
    +'<div class="composer-status" id="rgStatus" role="status"></div>'
    +'<div class="rg2-footbar"><button type="button" class="rg2-link" data-go="home">← 回首页</button></div>';
  var tok=null;
  try{ tok=(JSON.parse(localStorage.getItem('gq-rogue-live')||'null')||{}).token||null; }catch(e){}
  rgPrefetchDex();                              /* 局外首屏 bestDepth（P6-5，一次性） */
  if(!tok){ RG.token=null; RG.st=null; RG.shop=null; RG.sel=[]; rgPaintHome(); return; }
  RG.pending=true;
  rgPaintHome();                                /* 恢复期间先给开局页占位，避免白屏 */
  rgGetState(tok,function(err,d){
    if(RG.token&&RG.token!==tok) return;        /* 恢复期间用户已开新局：旧回包作废 */
    RG.pending=false;
    if(err||!d||!d.state||d.state.phase==='over'){
      rgClear(); RG.token=null; RG.st=null; RG.shop=null;
      rgPaintHome();
      rgMsg('上一局的会话已过期，重新开一局',true);
      return;
    }
    RG.token=tok; RG.st=d.state; RG.shop=d.shop||null; RG.sel=[];
    rgPaint();                                  /* 恢复：数字直接终值，不播动画 */
    rgMsg('已接回上一局（服务端 3 小时内的局都认）');
  });
}
