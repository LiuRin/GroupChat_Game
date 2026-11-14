/* rogue.js — 肉鸽牌局（扑克牌型 roguelike，Balatro 式垂直切片）
 * 规格来源：docs/ROGUE-PLAN.md §0/§5 + 附录 B（冻结口径：抽 8、每关 4 手出牌 + 3 次弃牌、每手 1–5 张）
 * 架构：服务端逐手权威结算，前端纯渲染 + 动画编排；回包先全量落内存，显示按 B.4 队列释放。
 * 断线恢复：localStorage `gq-rogue-live` 只存 token（B.1）；进视图 GET 一次性拉取，切走视图零请求
 *   （B.7.1：不做 soloAbandon，靠服务端 TTL 3h 接回；局内零轮询，每次 POST 回包即最新）。
 * 联调开关：下面 LIVE 一行——P2 服务端就绪后改 true 即切真接口，其余零改动。 */
import { $, esc, toastGrant } from './core.js';
import { S } from './store.js';
import { roomStatus } from './room.js';
import { gjson, apiPost } from './http.js';
import { rgPreviewBase, rgLevelNum, rgTypeOrder } from './rogue_preview.js';

/* ★★★ P2 联调开关：改成 true 即走真接口 /api/rogue/*（形状见 ROGUE-PLAN §5）；联调只改这一行 ★★★ */
const LIVE = true;

/* ---------- 会话内存（权威回包快照；localStorage 只存 token） ---------- */
var RG = { token:null, st:null, shop:null, sel:[], pending:false, anim:false,
           sort:'rank', bubble:null, upgOpen:true, played:null, hold:null,
           modal:null, typeOpen:null, dexData:null, dexLoading:false, lastDealKey:null,
           playBase:null, burst:false };
/* 动效队列：gen 计数作废机制（mines MN_FX 同款）——重建/切视图/新回包作废在途动画 */
var RG_FX = { t:[], gen:0 };
function rgFxClear(){ RG_FX.t.forEach(clearTimeout); RG_FX.t=[]; RG_FX.gen++; }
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
 * breakdown：[{kind:"hand"|"card"|"joker"|"held", ref, chips?, mult?, xmult?, after:{chips,mult}}]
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
                  flush:[35,4], full_house:[40,4], quads:[60,7], straight_flush:[100,8] };
var MOCK_TYPES = ['high_card','pair','two_pair','trips','straight','flush','full_house','quads','straight_flush'];
var TYPE_CN = { high_card:'高牌', pair:'对子', two_pair:'两对', trips:'三条', straight:'顺子',
                flush:'同花', full_house:'葫芦', quads:'四条', straight_flush:'同花顺' };
var CURVE = [[300,450,600],[800,1200,1600],[2000,3000,4000]];
var BLIND_CN = ['小盲注','大盲注','Boss 盲注'];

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
  if(ante<=3) return CURVE[ante-1][blindNo];
  var base=Math.round(2000*Math.pow(2.5,ante-3));
  return Math.round(base*(1+blindNo*0.5));
}
function mkDepth(ante,blindNo){ return (ante-1)*3+blindNo+1; }
function mkShop(st){
  var owned={}; st.jokers.forEach(function(j){ owned[j.id]=1; });
  var pool=MOCK_POOL.filter(function(j){ return !owned[j.id]; }).sort(function(){ return Math.random()-0.5; });
  var up={}; MOCK_TYPES.forEach(function(t){ up[t]=6; });
  return { jokers:pool.slice(0,2), rerollCost:5, upgradeCost:up, gain:MS.lastGain||{base:0,hands:0,interest:0,total:0} };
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
           blindName:BLIND_CN[0], blindReq:mkBlindReq(1,0), roundScore:0, money:4,
           hands:4, discards:3, hand:deck.splice(0,8), jokers:[], handLevels:mkLevels(),
           deckLeft:deck.length, depth:1,
           handTypeCounts:{}, curTarget:{handType:'pair', rank:10},
           deckMx:mkDeckMx(deck) };
  MS={st:st, shop:null, deck:deck, earned:0, dexOwned:[]};
  cb(null,{token:st.token, state:st});
}
function mockDraw(){
  var st=MS.st;
  while(st.hand.length<8 && MS.deck.length) st.hand.push(MS.deck.shift());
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
/* mock 出牌结算：产出 §5 形状的 breakdown（hand → card 左→右 → joker 左→右） */
function mockPlay(cards, cb){
  var st=MS.st;
  cards.forEach(function(c){
    var i=st.hand.findIndex(function(h){ return h.r===c.r&&h.s===c.s; });
    if(i>=0) st.hand.splice(i,1);
  });
  var det=mockDetect(cards), lv=st.handLevels[det.type];
  var chips=lv.chips, mult=lv.mult;
  var bd=[{kind:'hand', ref:det.type, chips:lv.chips, mult:lv.mult, after:{chips:chips,mult:mult}}];
  det.scoring.forEach(function(c){
    var face=c.r===14?11:(c.r>10?10:c.r);
    chips+=face;
    bd.push({kind:'card', ref:cards.indexOf(c), chips:face, after:{chips:chips,mult:mult}});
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
  st.roundScore+=score;
  mockDraw();
  var resp={score:score, handType:det.type, breakdown:bd, state:st};
  if(st.roundScore>=st.blindReq){
    resp.blindCleared=true;
    st.phase='shop';
    /* 2026-11-14 经济流重构：领钱再开商店——入账在进店前完成 */
    var gb=st.ante<=3?[0,3,4,5][st.ante]:5;
    var gi=Math.min(5,Math.floor(st.money/5));
    MS.lastGain={base:gb,hands:st.hands,interest:gi,total:gb+st.hands+gi};
    st.money+=MS.lastGain.total;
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
  mockDraw();
  cb(null,{state:st});
}
function mockShop(action, arg, cb){
  var st=MS.st, sh=MS.shop, msg=null;
  if(action==='buy'){
    var card=sh.jokers.filter(function(j){ return j.id===arg; })[0];
    if(!card) msg='这件已经卖出去了';
    else if(st.jokers.length>=5) msg='小丑槽已满';
    else if(st.money<card.cost) msg='钱不够';
    else{
      st.money-=card.cost;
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
    if(st.ante===3 && st.blindNo===2){ st.endless=true; gain=25; }  /* 三章通关一次性 +25 */
    else if(st.endless){ gain=10; }                                  /* 无尽层每层 +10 */
    else gain=5;                                                     /* 每过一关 +5 */
    if(st.blindNo<2) st.blindNo+=1;
    else { st.ante+=1; st.blindNo=0; }
    st.depth=Math.max(st.depth, mkDepth(st.ante,st.blindNo));
    st.phase='blind'; st.roundScore=0; st.hands=4; st.discards=3;
    st.blindName=BLIND_CN[st.blindNo];
    st.blindReq=mkBlindReq(st.ante,st.blindNo);
    MS.deck=mkDeck(); st.hand=MS.deck.splice(0,8); st.deckLeft=MS.deck.length;
    MS.shop=null;
    MS.earned+=gain;
    cb(null,{state:st, gain:gain});               /* B.7.3：cashout 回包带 gain */
    return;
  }
  cb(msg?{error:msg}:null, {state:st, shop:sh});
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
function MOCK(path, body, cb){
  if(path==='dex'){                             /* P6 契约：POST /api/rogue/dex，局外可用 */
    cb(null,{ dex:MS?MS.dexOwned.slice():[],
              all:mkMockDexAll(),
              me:{bestDepth:MS?MS.st.depth:3} });   /* 局外无会话给演示值，验证首屏战绩行 */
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
function rgCardKey(c){ return c.r*4+c.s; }
function rgCardHtml(c,cls,extra){
  /* v2：白牌是全场唯一实体——角标/大点数/花色/面值筹码，扇形由外层 .rg2-slot 提供 */
  return '<button type="button" class="'+cls+(rgRed(c.s)?' red':'')+' rg2-card" '+(extra||'')
    +' aria-label="'+rgRankTxt(c.r)+' '+rgSuitChar(c.s)+'">'
    +'<span class="rg2-corner">'+rgRankTxt(c.r)+'</span>'
    +'<b>'+rgRankTxt(c.r)+'</b><i>'+rgSuitChar(c.s)+'</i>'
    +'<span class="rg2-chip">'+rgChipVal(c.r)+'</span></button>';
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
/* 选牌预览 = 基础分（不剧透）：牌型等级筹码 + 计分牌面筹码，× 牌型等级倍率。
   小丑/增益一律不进预览，出牌后由 breakdown 逐事件释放（2026-11-14 用户拍板）。 */
function rg2Pv(){
  if(!RG.st||!RG.sel.length||RG.st.phase!=='blind') return null;
  try{ return rgPreviewBase(RG.st,rgSelIdxs()); }catch(e){ return null; }
}
function rgSticker(j){
  return 'stickers/'+esc(String(j.sticker).length<2?'0'+j.sticker:String(j.sticker))+'.webp';
}
function rgSortedHand(){ return RG.st.hand.slice().sort(function(a,b){
  return RG.sort==='rank' ? (b.r-a.r || a.s-b.s) : (a.s-b.s || b.r-a.r);
}); }
function rgDots(n,max){
  var s=''; for(var i=0;i<max;i++) s+=(i<n?'●':'<i>○</i>'); return s;
}
function rgBarCls(pct){ return pct<50?' mint':(pct<80?' amber':' red'); }
function h_set(html){ $('rgHost').innerHTML=html; }

/* 小丑槽条（blind 与 shop 共用；shop 阶段带卖按钮，悬浮/点击出效果提示 P6.6） */
function rgJrowHtml(st){
  var jrow='';
  for(var i=0;i<5;i++){
    var j=st.jokers[i];
    if(j){
      jrow+='<div class="rg2-jslot rg-jslot" data-rjslot="'+i+'">'
        +'<button type="button" class="rg-joker rg2-joker" data-rgj="'+esc(j.uid)+'" aria-label="'+esc(j.name)+'">'
        +'<img src="'+rgSticker(j)+'" alt="" width="44" height="44">'
        +'<span class="rg-jname">'+esc(j.name)+'</span></button>'
        +(st.phase==='shop'?'<button type="button" class="rg2-jsell" data-rgact="sell" data-rgsell="'
          +esc(j.uid)+'" data-rgarg="'+esc(j.uid)+'"'+(RG.pending?' disabled':'')+'>卖 $'+(j.sellV||1)+'</button>':'')
        +'<span class="rg2-jdesc"><b>'+esc(j.name)+'</b>'+esc(j.desc||'')+'</span>'
        +'</div>';
    } else jrow+='<div class="rg2-jslot"><span class="rg2-jph" aria-hidden="true"></span></div>';
  }
  return jrow;
}

/* 整块重建牌桌：blind 三区 / shop 面板 / over 结算卡，同一 .tbl 内替换（B.2）。
 * 动画期间（RG.anim）下手/手数/弃数/堆数用 RG.hold 冻结显示，结算完才换新。 */
function rgPaint(){
  var h=$('rgHost'); if(!h||!RG.st) return;
  var st=RG.st;
  if(RG.hold) st=Object.assign({},RG.st,RG.hold);
  if(st.phase==='over'){ rgPaintOver(); return; }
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
  var pct=Math.min(100,Math.round(st.roundScore/st.blindReq*100));
  var boss=st.blindNo===2, gap=Math.max(0,st.blindReq-st.roundScore);
  var danger=gap>0&&st.hands<=1;
  var pv=rg2Pv();
  var t=(pv&&TYPE_CN[pv.handType])||'';
  var lv=(pv&&pv.level)?rgLevelNum(pv.handType,pv.level.chips):0;
  var pc=pv?pv.chips:0, pm=pv?pv.mult:0;
  var eq=pv?('= '+pv.score):'选 1～5 张手牌';
  var jrow=rgJrowHtml(st);
  var played='';
  if(RG.played&&RG.played.length){
    RG.played.forEach(function(c,pi){
      played+=rgCardHtml(c,'pcard rg-pcard','data-rp="'+pi+'" tabindex="-1" disabled');
    });
  } else if(pv) played=rgPvChipHtml();
  else played='<span class="rg2-preview dim">点选手牌凑牌型 · 每手 1～5 张</span>';
  var lock=(RG.pending||RG.anim)?' disabled':'';
  var hand=(RG.hold?RG.hold.hand:rgSortedHand());
  var n=hand.length;
  var cards=hand.map(function(c,i){
    var k=rgCardKey(c), sel=RG.sel.indexOf(k)>=0;
    return '<span class="rg2-slot'+(dealing?' rg2-deal':'')+'" style="'+rg2Fan(i,n)+'">'
      +rgCardHtml(c,'rg-card'+(sel?' sel':''),
        'data-rgk="'+k+'" aria-pressed="'+sel+'"'
        +' data-tip="筹码 '+rgChipVal(c.r)+' · '+RG_SUIT_CN[c.s]+'"')
      +'</span>';
  }).join('');
  var reward=new Array((st.blindNo||0)+4).join('$');
  h.innerHTML='<div class="tbl rg-tbl rg2-tbl" id="rgTable"><div class="rg2-wrap">'
    /* ── 左轨：Balatro 式仪表，全部有效信息一屏读完 ── */
    +'<aside class="rg2-rail">'
    +'<div class="rg2-panel rg2-blind'+(boss?' boss':'')+(danger?' rg2-danger':'')+'">'
    +'<div class="rg2-kicker">BLIND · '+(st.endless?'ENDLESS':'ANTE '+st.ante)+'</div>'
    +'<div class="rg2-blind-name">'+(st.endless?'无尽层 · ':'第'+st.ante+'章 · ')+esc(st.blindName)+'</div>'
    +'<div class="rg2-req"><small>至少得分</small><b>'+st.blindReq+'</b></div>'
    +'<div class="rg2-reward"><span>击败奖励</span><b>'+reward+'</b></div>'
    +'<div class="rg2-progress rg-bar" id="rgBar"><i style="width:'+pct+'%"></i></div>'
    +'<div class="rg2-need"><span>'+(gap>0?'还差 <b>'+gap+'</b> 分':'<b>已达标</b>')+'</span>'
    +'<span>剩 '+st.hands+' 手</span></div></div>'
    +'<div class="rg2-panel rg2-scorebox"><small>回合分数 / 第 '+st.depth+' 层</small>'
    +'<b class="rg-score" id="rgScore" data-v="'+st.roundScore+'">'+st.roundScore+'</b></div>'
    +'<div class="rg2-panel rg2-calc rg-countline" id="rgCount">'+rgCalcInner()+'</div>'
    +'<div class="rg2-counters">'
    +'<div class="rg2-counter'+(st.hands===0?' zero':'')+'"><small>出牌</small><b>'+st.hands+'</b></div>'
    +'<div class="rg2-counter'+(st.discards===0?' zero':'')+'"><small>弃牌</small><b>'+st.discards+'</b></div>'
    +'<div class="rg2-counter"><small>底注</small><b>'+st.ante+(st.endless?'+':'')+'</b></div>'
    +'<div class="rg2-counter"><small>回合</small><b>'+st.depth+'</b></div></div>'
    +'<div class="rg2-wallet"><small>钱包</small><b class="rg-money" id="rgMoney">$'+st.money+'</b></div>'
    +'<div class="rg2-railtools">'
    +'<button type="button" class="rg2-link" data-rgact="types">牌型一览</button>'
    +'<button type="button" class="rg2-link" data-rgact="dex">收藏图鉴</button></div>'
    +'</aside>'
    /* ── 中央：小丑 → 舞台 → 扇形手牌 + 牌堆 → 操作 ── */
    +'<section class="rg2-main">'
    +'<div class="rg2-jrow rg-jrow" id="rgJrow">'+jrow+'</div>'
    +'<div class="rg2-stage"><span class="rg2-stageinfo">'
    +(RG.played&&RG.played.length?'SCORING':(RG.sel.length?'SELECTED '+RG.sel.length+' / 5':'PLAY AREA'))+'</span>'
    +'<div class="rg2-played rg-played" id="rgPlayed">'+played+'</div></div>'
    +'<div class="rg2-bottom"><div class="rg2-hand" id="rgHand">'+cards+'</div>'
    +'<div class="rg2-deck" data-rgact="deckmx" role="button" tabindex="0" aria-label="查看牌组">'
    +'<div class="rg2-deckcard">✦</div><b>'+st.deckLeft+' / 52</b><span>查看牌组</span></div></div>'
    +'<div class="rg2-actions">'
    +'<button type="button" class="rg2-btn play" data-rgact="play"'
    +((RG.sel.length&&st.hands>0&&!lock)?'':' disabled')+'>出牌<kbd>↵</kbd></button>'
    +'<button type="button" class="rg2-btn sort" data-rgact="sort"'+lock+'>理牌 · '
    +(RG.sort==='rank'?'点数':'花色')+'</button>'
    +'<button type="button" class="rg2-btn discard" data-rgact="discard"'
    +((RG.sel.length&&st.discards>0&&!lock)?'':' disabled')+'>弃牌<kbd>D</kbd></button>'
    +'</div></section></div></div>';
}
/* 计分区内部结构（P6.7 #7：nowrap 防手机端换行跳动；选牌时经 rgPaintCalc 原地刷新） */
function rgCalcInner(){
  /* 出牌动画期间：计分区定格在「牌型等级」基础值，后续 breakdown 逐事件把
     牌面筹码 / 小丑 / 持有增益加进来（Balatro 口径，选牌阶段绝不剧透最终分）。 */
  var scoring=!!(RG.played&&RG.played.length&&RG.playBase);
  var pv=scoring?RG.playBase:rg2Pv();
  var t=pv?(TYPE_CN[pv.handType]||pv.handType):null;
  var lv=pv?rgLevelNum(pv.handType,pv.level&&pv.level.chips):'';
  var pc=pv?pv.chips:0, pm=pv?pv.mult:0;
  var note=scoring?'结算中 · 逐张加成':(pv?'基础伤害 · 出牌后结算小丑':'选牌后显示基础伤害');
  return '<div class="rg2-handtype">'+(t?('<b>'+esc(t)+'</b><i>L'+lv+'</i>'):'牌型 · 待选')+'</div>'
    +'<div class="rg2-eq"><b class="rg-chips rg2-chips" id="rgChips" data-v="'+pc+'">'+pc+'</b>'
    +'<i>×</i><b class="rg-mult rg2-mult" id="rgMult" data-v="'+pm+'">'+pm+'</b></div>'
    +'<div class="rg2-eqtotal'+(scoring?' scoring':'')+'">'
    +(pv?'<b>'+pv.chips*pv.mult+'</b>':'')+'<i>'+note+'</i></div>';
}
function rgPaintCalc(){
  var c=$('rgCount'); if(c) c.innerHTML=rgCalcInner();
}

/* P6-1 选牌预览：rgPreview（rogue_preview.js 纯函数，§5 冻结序）非权威，仅供出牌前参考。
 * 显示「对子 L1 ｜ 42 × 4 ＝ 168」，近似项（chance 期望 / Misprint 区间）走 notes 小字。 */
function rgSelIdxs(){
  /* 选中卡键 → 手牌下标（升序即出牌序 = 手牌左→右，与服务端 _resolve_cards 一致） */
  var out=[], hand=(RG.st&&RG.st.hand)||[];
  hand.forEach(function(c,i){ if(RG.sel.indexOf(rgCardKey(c))>=0) out.push(i); });
  return out;
}
function rgPvChipHtml(){
  var pv=rg2Pv();
  if(!pv) return '<span class="rg2-preview dim">点选手牌凑牌型 · 每手 1～5 张</span>';
  var t=TYPE_CN[pv.handType]||pv.handType;
  var txt=esc(t)+' <b>L'+rgLevelNum(pv.handType,pv.level&&pv.level.chips)+'</b> · '
    +pv.chips+' × '+pv.mult+' ＝ <b>'+pv.score+'</b>'
    +'<span class="rg2-pvbase">基础伤害 · 小丑与增益出牌后结算</span>';
  return '<span class="rg2-preview">'+txt+'</span>';
}
function rgPaintShop(){
  var st=RG.st, sh=RG.shop;
  if(!sh){ rgOpenShop(); return; }
  var lock=RG.pending?' disabled':'';
  var cards=sh.jokers.map(function(j,i){
    var poor=st.money<j.cost, full=st.jokers.length>=5;
    return '<div class="rg2-shopcard" data-rgid="'+esc(j.id)+'" style="--rg2-i:'+i+'"><span class="rg2-price">$'+j.cost+'</span>'
      +'<img src="'+rgSticker(j)+'" alt="" width="48" height="48">'
      +'<b>'+esc(j.name)+'</b><span class="rg2-shopdesc">'+esc(j.desc)+'</span>'
      +'<button type="button" class="rg2-buy" data-rgact="buy" data-rgarg="'+esc(j.id)+'"'
      +((poor||full||RG.pending)?' disabled':'')+'>'+(poor?'钱不够':(full?'槽位已满':'买入'))+'</button>'
      +'</div>';
  }).join('')||'<span class="rg2-shophint">这店的好东西卖完了，重掷或兑现走人</span>';
  var ups=RG.upgOpen?MOCK_TYPES.map(function(t){
      var lv=st.handLevels[t], c=sh.upgradeCost[t], poor=st.money<c;
      return '<button type="button" class="rg2-uprow" data-rgup="'+t+'"'+((poor||RG.pending)?' disabled':'')+'>'
        +'<b>'+TYPE_CN[t]+'</b><span class="rg2-uplv">'+lv.chips+' × '+lv.mult+'</span>'
        +'<span class="rg2-upnote">+10 筹码 +1 倍率</span><span class="rg2-upprice">$'+c+'</span></button>';
    }).join(''):'';
  var gain=sh.gain||{total:0,base:0,hands:0,interest:0};
  /* 商店信息架构（2026-11-14 用户拍板，对齐 Balatro 流程）：
     左栏 = 招牌 / 通关兑现（本关入账 + 下一关合一条）/ 可用余额；
     右栏 = OWNED 小丑槽放顶部 / 货架 / 升级重掷。
     原来「本关入账 $9」与「钱包 $2」并排容易误读成两笔可用的钱，现改成
     「已入账 +$9」挂在与下一关按钮同一张兑现卡里，钱包明确写「可用余额」。 */
  h_set('<div class="tbl rg-tbl rg2-tbl" id="rgTable"><div class="rg2-shop">'
    +'<aside class="rg2-shopaside">'
    +'<div class="rg2-sign"><div class="rg2-kicker">'+(st.endless?'ENDLESS':'ANTE '+st.ante)+'</div>'
    +'<b>SHOP</b><small>来变强吧！</small></div>'
    +'<div class="rg2-panel rg2-cashout"><div class="rg2-kicker">CLEARED · 通关兑现</div>'
    +'<div class="rg2-gain"><b>+$'+gain.total+'</b><small>本关已入账</small></div>'
    +'<div class="rg2-shopfoot">过关 $'+gain.base+' · 剩手 $'+gain.hands+' · 利息 $'+gain.interest+'</div>'
    +'<button type="button" class="btn primary rg2-next" data-rgact="next"'+lock
    +'>下一关 →</button></div>'
    +'<div class="rg2-wallet"><small>可用余额</small><b class="rg-money" id="rgMoney" data-v="'
    +st.money+'">$'+st.money+'</b></div>'
    +'</aside>'
    +'<section class="rg2-shopgoods">'
    +'<div class="rg2-panel rg2-owned"><div class="rg2-kicker">OWNED · '+st.jokers.length
    +' / 5 <span class="rg2-ownedhint">点「卖」可以换钱</span></div>'
    +'<div class="rg2-jrow rg-jrow" id="rgJrow">'+rgJrowHtml(st)+'</div></div>'
    +'<div class="rg2-panel rg2-shelfbox"><div class="rg2-kicker" style="margin-bottom:9px">货架 · 小丑牌</div>'
    +'<div class="rg2-shelf">'+cards+'</div>'
    +'<div class="rg2-shopbar" style="margin-top:14px">'
    +'<button type="button" class="btn" data-rgact="upgtoggle"'+lock+'>升级牌型'
    +(RG.upgOpen?' ▲':' ▼')+'</button>'
    +'<button type="button" class="btn" data-rgact="reroll"'+lock+'>重掷 $'+sh.rerollCost+'</button></div>'
    +(RG.upgOpen?'<div class="rg2-ups" id="rgUps" style="margin-top:10px">'+ups+'</div>':'')
    +'</div>'
    +'<p class="rg2-shopfoot">小丑槽 '+st.jokers.length+' / 5 · 升级 $6 起每级 +$2 · 重掷 $5 起每次 +$1</p>'
    +'</section></div></div>');
}
function rgPaintOver(){
  var st=RG.st;
  h_set('<div class="tbl rg-tbl rg2-tbl rg-dead" id="rgTable">'
    +'<div class="solo-result rg-over rg2-over"><div class="rg2-kicker">RUN ENDED</div>'
    +'<div class="rg2-deadbig">GAME OVER</div>'
    +'<div class="rg2-depth">最深抵达 <b>第 '+st.depth+' 层</b></div>'
    +'<p>积分已按「每过一关 +5、通关三章 +25、无尽每层 +10」自动入账，榜单按最深层数</p>'
    +'<div class="rg2-homebtns"><button type="button" class="btn primary" data-rgact="new">再来一局</button>'
    +'<button type="button" class="btn" data-go="home">回首页</button></div></div></div>');
}
/* 开局页（B.3.6）：标题 + 一句话玩法 + 折叠规则 + 开局按钮 */
function rgPaintHome(){
  h_set('<div class="tbl rg-tbl rg2-tbl rg-home rg2-home"><div class="rg2-poster">ROGUE RUN · 20</div>'
    +'<h3>肉鸽牌局</h3>'
    +'<p class="rg2-lede">抽 8 张牌，每关最多出 4 手、弃 3 次。凑牌型打伤害，过了盲注进商店买小丑，三章打穿进无尽层。</p>'
    +'<details class="liar-rules rg-rules"><summary>第一次来？看看规矩</summary><ol>'
    +'<li>每手出 1～5 张，牌型越大伤害越高：高牌 5×1 → 对子 10×2 → 两对 20×2 → 三条 30×3 → 顺子 30×4 → 同花 35×4 → 葫芦 40×4 → 四条 60×7 → 同花顺 100×8</li>'
    +'<li>牌面筹码按点数算：2–10 面值，J/Q/K 记 10，A 记 11；伤害 =（牌型筹码 + 牌面筹码）× 倍率</li>'
    +'<li>每关 4 手出牌 + 3 次弃牌，弃牌一次扔 1～5 张换新牌</li>'
    +'<li>过关奖励 $3/$4/$5 + 剩手每手 $1，利息每 $5 得 $1（单关上限 $5）；重掷 $5 起每次 +$1</li>'
    +'<li>商店里买小丑（最多 5 槽）或升级牌型（+10 筹码 +1 倍率）；三章打穿进无尽层，基数 ×2.5</li>'
    +'<li>花色摸鱼♠/加班♥/整活♣/潜水♦ 只影响个别小丑的触发条件，牌面本身没区别</li>'
    +'</ol></details>'
    +'<div class="rg2-homebtns"><button type="button" class="btn primary" data-rgact="new">开局 →</button>'
    +'<button type="button" class="btn" data-rgact="dex">收藏图鉴</button></div>'
    +'</div>');
  if(RG.dexData&&RG.dexData.me&&RG.dexData.me.bestDepth){
    var ml=document.createElement('p');
    ml.className='rg-meline rg2-meline';
    ml.innerHTML='最深抵达 <b>第 '+RG.dexData.me.bestDepth+' 层</b> · 已收藏 '
      +(RG.dexData.dex||[]).length+' / '+(RG.dexData.all||[]).length;
    var host=document.querySelector('#rgHost .rg-home');
    if(host) host.appendChild(ml);
  }
}

/* ==================================================================
 * 弹层三件套（P6-2 牌型面板 / P6-4 牌组矩阵 B 档 / P6-3 收藏图鉴）
 * 统一挂 #rgModalHost（rgPaint 重建 rgHost 时不受影响），backdrop 点击关闭；
 * 手机 390 宽内滚动；触控目标 ≥44px；无 hover 依赖。
 * ================================================================== */
function rgModalShell(title,inner){
  /* v2：PC 宽版卡片（老版 370px 窄卡 + 11px 字被用户点名「太窄、字小」） */
  return '<div class="rg-modal rg2-modal" data-rgclose="1"><div class="rg-modal-card" role="dialog" aria-label="'+esc(title)+'">'
    +'<div class="rg-modal-head"><b>'+esc(title)+'</b>'
    +'<button type="button" class="rg-modal-x" data-rgact="closemodal" aria-label="关闭">✕</button></div>'
    +inner+'</div></div>';
}
function rgOpenModal(kind){
  RG.modal=(RG.modal===kind)?null:kind;
  if(kind==='types') RG.typeOpen=null;
  rgPaintModal();
}
function rgPaintModal(){
  var host=$('rgModalHost'); if(!host) return;
  if(!RG.modal){ host.innerHTML=''; return; }
  if(RG.modal==='types') rgPaintTypes();
  else if(RG.modal==='deckmx') rgPaintDeck();
  else if(RG.modal==='dex') rgPaintDex();
  /* P6.9：数据回包重绘会保留卡片内部 scrollTop，导致「点开就看不到顶部」。
     每次重绘归零 + CSS 把 .rg-modal-head 做 sticky，标题与关闭按钮永远可见。 */
  var card=host.querySelector('.rg-modal-card');
  if(card) card.scrollTop=0;
}

/* P6-2 牌型面板：9 行（等级/名/筹码×倍率/#handTypeCounts）等级降序；行点开说明+示例牌 */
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
  straight_flush:{ desc:'同花又是顺子（含 A2345 低顺同花），全表最大。',
    cards:[[5,2],[6,2],[7,2],[8,2],[9,2]], score:[0,1,2,3,4] }
};
function rgMiniCard(c,scored){
  return '<span class="rg-mini rg2-mini'+(rgRed(c[1])?' red':'')+(scored?' mscore':'')+'"'
    +' aria-hidden="true"><b>'+rgRankTxt(c[0])+'</b><i>'+rgSuitChar(c[1])+'</i></span>';
}
function rgPaintTypes(){
  var st=RG.st||{};
  var lv=st.handLevels||{}, cnt=st.handTypeCounts||{};
  var rows=rgTypeOrder().map(function(t){
    var l=lv[t]||{chips:MOCK_BASE[t][0],mult:MOCK_BASE[t][1]};
    var open=RG.typeOpen===t, info=TYPE_INFO[t];
    var h='<div class="rg2-trow'+(open?' open':'')+'">'
      +'<button type="button" class="rg2-trowbtn" data-rgtype="'+t+'"'
      +' aria-expanded="'+(open?'true':'false')+'">'
      +'<span class="rg2-tlv">L'+rgLevelNum(t,l.chips)+'</span>'
      +'<b>'+TYPE_CN[t]+'</b>'
      +'<span class="rg2-tval">'+l.chips+' × '+l.mult+'</span>'
      +'<span class="rg2-tcnt">打过 '+(cnt[t]||0)+' 次</span></button>';
    if(open)
      h+='<div class="rg2-tdetail"><p>'+esc(info.desc)+'</p>'
        +'<div class="rg2-tcards">'+info.cards.map(function(c,i){
            return rgMiniCard(c,info.score.indexOf(i)>=0); }).join('')+'</div>'
        +'<p class="rg-tnote">高亮 = 计分牌（计面值筹码、触发 card_scored 小丑）</p></div>';
    return h+'</div>';
  }).join('');
  var host=$('rgModalHost'); if(!host) return;
  host.innerHTML=rgModalShell('牌型一览 · 本局现值',
    '<p class="rg-tnote" style="margin:0 0 10px">点任意一行展开牌型说明与计分示例；等级越高，基础筹码与倍率越大。</p>'
    +'<div class="rg2-tlist">'+rows+'</div>');
}

/* P6-4 牌组矩阵 B 档：13 列（2..A）×4 行（花色）计数格（st.deckMx）；
 * 高亮随选中集联动：选同花→主花色整行 / 顺子→可连点数列 / 对子→同点数列；无选中不高亮 */
function rgDeckHi(){
  var hi={rows:{},cols:{}};
  var cards=(RG.st?rgSortedHand():[])
    .filter(function(c){ return RG.sel.indexOf(rgCardKey(c))>=0; });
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
      +'<p class="rg-tnote"><b>蓝格＝牌堆里还有 · 灰点＝已摸走（含手中）。</b>'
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
function rgPaintDex(){
  var host=$('rgModalHost'); if(!host) return;
  if(RG.dexLoading||!RG.dexData){
    host.innerHTML=rgModalShell('收藏图鉴',
      '<p class="rg-tnote">'+(RG.dexLoading?'加载中…':'收藏数据不可用')+'</p>');
    return;
  }
  var d=RG.dexData, dex=d.dex||[], owned={};
  dex.forEach(function(id){ owned[id]=1; });
  var cells=d.all.map(function(j){
    if(owned[j.id])
      return '<div class="rg2-dexcell on"><img src="'+rgSticker(j)+'" alt="" width="64" height="64">'
        +'<b>'+esc(j.name)+'</b><span>'+esc(j.desc)+'</span></div>';
    return '<div class="rg2-dexcell"><span class="rg2-dexq" aria-hidden="true">?</span>'
      +'<b>??？</b></div>';
  }).join('');
  var meLine=(d.me&&d.me.bestDepth)
    ?'<p class="rg-tnote" style="margin:0 0 10px">最深抵达 <b style="color:var(--rg2-amber)">第 '
      +d.me.bestDepth+' 层</b></p>':'';
  host.innerHTML=rgModalShell('收藏图鉴 · '+dex.length+' / '+d.all.length,
    meLine+'<div class="rg2-dexgrid">'+cells+'</div>');
}
/* 局外首屏战绩（P6-5）：进视图后台拉一次 dex，回包后局部补 bestDepth 行（零轮询） */
function rgPrefetchDex(){
  if(RG.dexData) return;
  if(LIVE&&!(S.PASS&&S.PASS.id)) return;   /* 匿名 403 静默：局外不拉、不弹注册门 */
  rgDexFetch(function(err,d){
    if(err||!d||!d.all) return;
    RG.dexData=d;
    if(!RG.token&&!RG.modal&&S.view==='rogue') rgPaintHome();
  });
}

/* ---------- 动效（B.4）：P0 = A1–A5 全做；P1 做 A6/A7/A8/A10/A11/A12/A13/A14；P2（A15–A20）暂缓 ---------- */
function rgCountTo(el,to,ms){
  if(!el) return;
  var from=Number(el.dataset.v||el.textContent||0);
  el.dataset.v=to;
  if(rgReduce()||from===to){ el.textContent=to; return; }
  var t0=null;
  function step(ts){
    if(!t0) t0=ts;
    var p=Math.min(1,(ts-t0)/ms), v=Math.round(from+(to-from)*(1-Math.pow(1-p,3)));
    el.textContent=v;
    if(p<1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}
/* 飘字：挂在 .rg-tbl（position:relative）上，按目标元素定位（A4/A6/A7/A8/A12） */
function rgFloat(target,text,cls){
  var tbl=$('rgTable'); if(!tbl||!target) return;
  var tr=tbl.getBoundingClientRect(), r=target.getBoundingClientRect();
  var f=document.createElement('span');
  f.className='rg-float '+(cls||'');
  f.textContent=text;
  f.style.left=Math.max(6,Math.round(r.left-tr.left+r.width/2-30))+'px';
  f.style.top=Math.round(r.top-tr.top-4)+'px';
  tbl.appendChild(f);
  rgFxAt(function(){ if(f.parentNode) f.parentNode.removeChild(f); }, rgReduce()?200:900);
}
function rgBanner(text,gold){
  var tbl=$('rgTable'); if(!tbl) return;
  var b=document.createElement('div');
  b.className='rg-banner'+(gold?' gold':'');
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
/* breakdown 单事件（A5/A6/A7/A8/A10；播放序 = §5 冻结算分序 = 数组序） */
function rgStepFx(ev){
  var chips=$('rgChips'), mult=$('rgMult'), line=$('rgCount');
  if(ev.kind==='hand'){                                       /* A5：牌型 chip 点亮 */
    if(line){ line.classList.remove('rg-lit'); void line.offsetWidth; line.classList.add('rg-lit'); }
    rgFloat($('rgScore')||line, TYPE_CN[ev.ref]||ev.ref, 'rg-fhand');
    if(chips) rgCountTo(chips, ev.after.chips, 200);          /* A3：after 值滚动 */
    if(mult) rgCountTo(mult, ev.after.mult, 200);
    return;
  }
  var target=null;
  if(ev.kind==='card') target=document.querySelector('[data-rp="'+ev.ref+'"]');
  else if(ev.kind==='joker') target=document.querySelector('[data-rjslot="'+ev.ref+'"] .rg-joker');
  /* held 的 ref 指向手牌区剩余牌：手牌显示序可能与服务端序不一致，统一退化为计分行脉冲（A10 兜底） */
  if(!target && line){                                        /* A10：ref 定位失败不中断队列 */
    line.classList.remove('rg-lit'); void line.offsetWidth; line.classList.add('rg-lit');
  }
  if(target){
    target.classList.remove('rg-pop','rg-glow','rg2-jfire'); void target.offsetWidth;
    target.classList.add(ev.kind==='joker'?'rg-glow rg2-jfire':'rg-pop');
  }
  /* P6.9：小丑进场要「看得见」——卡片金边脉冲 + 计分区一跳 + 触发飘字，
     因为选牌阶段不再预告小丑加成，增益全靠出牌后这段动画交代。 */
  if(ev.kind==='joker'){
    if(line){ line.classList.remove('rg2-hot'); void line.offsetWidth; line.classList.add('rg2-hot'); }
    rgFloat(target||line,'小丑触发','rg2-fjoker');
    if(target) rgFxAt(function(){ target.classList.remove('rg2-jfire'); },760);
  }
  if(ev.chips){ rgFloat(target||line,'+'+ev.chips,'rg-fchips'); }
  if(ev.mult){ rgFloat(target||line,'+'+ev.mult+' 倍','rg-fmult'); }
  if(ev.xmult){                                               /* A8：倍率大弹跳 amber→red + 金「×N」 */
    if(mult){ mult.classList.remove('rg-xhot'); void mult.offsetWidth; mult.classList.add('rg-xhot'); }
    rgFloat(mult||line,'×'+ev.xmult,'rg-fx');
  }
  if(ev.after){
    if(chips) rgCountTo(chips, ev.after.chips, 200);
    if(mult) rgCountTo(mult, ev.after.mult, 200);
    /* 总分随 breakdown 逐段揭晓（预览只给基础分，最终分在这里才出现） */
    var tot=line?line.querySelector('.rg2-eqtotal b'):null;
    if(tot) rgCountTo(tot, ev.after.chips*ev.after.mult, 200);
  }
}
/* play 回包显示队列（B.3.2）：出牌卡落已出牌区 → 逐事件步进 → 手伤害飘字 → roundScore 滚动
 * → 盲注击破横幅（900ms 后切商店）或终局结算卡。权威状态已全量落 RG，显示按队列释放。 */
function rgRunPlayFx(d,playedCards){
  rgFxClear();
  var gen=RG_FX.gen;
  RG.st=d.state;
  RG.sel=[]; RG.played=playedCards; RG.anim=true;
  /* 计分区从「牌型等级」起算：预览只给基础伤害不出小丑，最终分由 breakdown
     逐事件滚动揭晓。第一个 hand 事件的 after 就是等级 chips/mult。 */
  var first=(d.breakdown&&d.breakdown[0])||null;
  RG.playBase=(first&&first.after)?{
    handType:d.handType, level:{chips:first.after.chips,mult:first.after.mult},
    chips:first.after.chips, mult:first.after.mult,
    score:first.after.chips*first.after.mult, notes:[]
  }:null;
  function finish(){
    RG.hold=null; RG.played=null; RG.anim=false; RG.playBase=null;
    if(d.blindCleared){
      /* 击破横幅打在当前（已计完分的）盲注画面上，900ms 后切商店面板 */
      var tbl=$('rgTable');
      if(tbl&&!rgReduce()){
        h_set(tbl.outerHTML);                   /* 冻结这一帧的盲注画面 */
        rgShake();
        var bar=$('rgBar');                     /* 血条满格闪白（A11） */
        if(bar){ bar.classList.remove('rg-full'); void bar.offsetWidth; bar.classList.add('rg-full'); }
        rgBanner('✓ 达标 · 盲注击破！',true);
        if(d.gain!=null) toastGrant(d.gain,'肉鸽牌局');
        rgFxAt(function(){ if(gen!==RG_FX.gen) return; rgOpenShop(); }, 900);
        return;
      }
      rgBanner('✓ 达标 · 盲注击破！',true);
      if(d.gain!=null) toastGrant(d.gain,'肉鸽牌局');
      rgOpenShop();
      return;
    }
    if(d.over){
      rgClear();                                /* 终局清快照（B.3.7） */
      rgPaint();
      rgBanner('本局终了');
      return;
    }
    rgPaint();
    rgSave();
  }
  if(rgReduce()){                               /* reduce：数字直跳终值、无位移 */
    RG.hold=null; RG.playBase=null;
    if(d.over){ rgClear(); rgPaint(); }
    else if(d.blindCleared){ rgOpenShop(); if(d.gain!=null) toastGrant(d.gain,'肉鸽牌局'); }
    else { rgPaint(); rgSave(); }
    return;
  }
  rgPaint();                                    /* 出牌卡落已出牌区（下排仍是旧手牌） */
  var chips=$('rgChips'), mult=$('rgMult');
  var t=120;
  d.breakdown.forEach(function(ev){
    rgFxAt(function(){ if(gen!==RG_FX.gen) return; rgStepFx(ev); }, t);
    t+=360;                                     /* A2：事件步进 ≈360ms（P6.8 用户拍板放慢） */
    if(ev.xmult&&Math.abs(ev.xmult)>=2) t+=380; /* A15 简版：大 xmult 拉长步进（顿帧） */
  });
  rgFxAt(function(){ if(gen!==RG_FX.gen) return;
    rgFloat($('rgPlayed'), '+'+d.score, 'rg-fscore');                     /* A4 手伤害飘字 */
    rgCountTo($('rgScore'), d.state.roundScore, 800);                    /* roundScore 滚动 */
    if(d.blindCleared) rgBurstClear();                                    /* P6.9 达标爆表 */
  }, t);
  t+=1100;
  rgFxAt(function(){ if(gen!==RG_FX.gen) return; finish(); }, t);
}
/* 过关后进商店：§5 的 play 回包不带 shop，商店数据走一次 GET state（rogue 无轮询，此为一次性拉取） */
function rgOpenShop(){
  RG.played=null; RG.anim=false;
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
function rgNew(){
  if(RG.pending||RG.anim) return;
  RG.pending=true; rgFxClear();
  rgMsg('');
  rgPaintHome();
  rgPost('new',{},function(err,d){
    RG.pending=false;
    if(err){ rgMsg(String(err.error||err),true); rgPaintHome(); return; }
    RG.token=d.token; RG.st=d.state; RG.shop=null; RG.sel=[]; RG.lastDealKey=null; RG.bubble=null; rgTipHide(); RG.upgOpen=true;
    rgSave(); rgPaint();
  });
}
function rgPlay(){
  if(RG.pending||RG.anim||!RG.st||RG.st.phase!=='blind') return;
  if(!RG.sel.length||RG.st.hands<=0) return;
  var cards=rgSortedHand().filter(function(c){ return RG.sel.indexOf(rgCardKey(c))>=0; })
    .map(function(c){ return {r:c.r,s:c.s}; });   /* 按手牌左→右序发送（与服务端算分序一致，B.3.2） */
  var tok=RG.token;
  /* 冻结旧显示：手=未选中的牌（服务端已把新牌算好，动画期间先不给看） */
  RG.hold={ hand:rgSortedHand().filter(function(c){ return RG.sel.indexOf(rgCardKey(c))<0; }),
            hands:RG.st.hands, discards:RG.st.discards, deckLeft:RG.st.deckLeft,
            roundScore:RG.st.roundScore };
  RG.pending=true; rgPaint();
  rgPost('play',{token:RG.token,cards:cards},function(err,d){
    RG.pending=false;
    if(err){ RG.hold=null; RG.sel=[]; rgMsg(String(err.error||err),true); rgPaint(); return; }
    if(d.state&&d.state.token!==tok){ RG.hold=null; return; }   /* 回包 token 不符：整包丢弃（B.5） */
    rgMsg('');
    rgRunPlayFx(d,cards);
  });
}
function rgDiscard(){
  if(RG.pending||RG.anim||!RG.st||RG.st.phase!=='blind') return;
  if(!RG.sel.length||RG.st.discards<=0) return;
  var cards=RG.sel.map(function(k){ return {r:Math.floor(k/4),s:k%4}; });
  var tok=RG.token;
  RG.pending=true; rgPaint();
  rgPost('discard',{token:RG.token,cards:cards},function(err,d){
    RG.pending=false;
    if(err){ rgMsg(String(err.error||err),true); RG.sel=[]; rgPaint(); return; }
    if(d.state&&d.state.token!==tok) return;
    RG.st=d.state; RG.sel=[]; RG.played=null;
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
function rgShopAct(action,arg,anchor){
  if(RG.pending||!RG.st||RG.st.phase!=='shop') return;
  if(action==='upgtoggle'){ RG.upgOpen=!RG.upgOpen; rgPaint(); return; }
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
  rgPost('shop',{token:RG.token,action:action,arg:arg||null},function(err,d){
    RG.pending=false;
    if(err){ rgMsg(String(err.error||err),true); rgPaint(); return; }
    RG.st=d.state;
    RG.shop=(action==='next')?null:(d.shop||RG.shop);           /* next = 离店（B.7.4）；sell 留在店 */
    if(action==='buy') RG.dexData=null;                         /* 买过即解锁：下次开图鉴重拉 */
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
  return '<b>'+esc(j.name)+'</b><span>'+esc(j.desc)+'</span>';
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
  rgTipShowHtml('<b>'+esc(j.name)+'</b><span>'+esc(j.desc||'')+'</span>', anchor);
}
var _rgTipAnchor=null;
function rgTipRepos(){
  if(!_rgTipAnchor||!document.body.contains(_rgTipAnchor)){ rgTipHide(); return; }
  var tip=document.getElementById('rgTip');
  if(!tip||tip.style.display==='none') return;
  var r=_rgTipAnchor.getBoundingClientRect();
  if(r.width===0&&r.height===0){ rgTipHide(); return; }   /* 锚点失联（重渲染/滚出） */
  var w=tip.offsetWidth, h=tip.offsetHeight;
  var top=r.bottom+8;
  if(top+h>window.innerHeight-8) top=r.top-h-8;
  top=Math.max(8, Math.min(top, window.innerHeight-h-8));  /* P6.8：两轴全域夹紧，绝不出屏 */
  var left=Math.max(8, Math.min(r.left, window.innerWidth-w-8));
  tip.style.left=left+'px'; tip.style.top=top+'px';
}
function rgTipShowHtml(html, anchor){
  var tip=rgTipEl();
  tip.innerHTML=html;
  var r=anchor.getBoundingClientRect();
  if(r.width===0&&r.height===0){ rgTipHide(); return; }    /* 失联锚点不显示 */
  _rgTipAnchor=anchor;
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
  var tip=document.getElementById('rgTip');
  if(tip) tip.style.display='none';
}
function rgTipToggle(uid, anchor){
  if(RG.bubble===uid){ RG.bubble=null; rgTipHide(); }
  else { RG.bubble=uid; rgTipShow(uid, anchor); }
}
var _rgHoverDev=(window.matchMedia&&window.matchMedia('(hover:hover)').matches);
document.addEventListener('mouseover',function(e){
  if(S.view!=='rogue'||!e.target||!e.target.closest) return;
  /* 小丑的介绍文字改由纯 CSS 气泡负责（.rg2-jdesc，@media(hover:hover)）——
     不依赖模块级 hover 探测/uid 匹配，PC 悬浮必出；点击/点按仍走下面的
     rgTipToggle 钉住框，手机也能看。两者不再互相抢。 */
  if(e.target.closest('[data-rgj]')) return;
  /* P6.7 #1：手牌悬浮提示走 body 级置顶框（原 ::after 会被手牌滚动容器裁切） */
  if(!_rgHoverDev) return;
  var kc=e.target.closest('[data-rgk]');
  if(kc&&!kc.disabled&&RG.st&&RG.st.phase==='blind'){
    var tipAttr=kc.getAttribute('data-tip');
    if(tipAttr) rgTipShowHtml('<span>'+esc(tipAttr)+'</span>', kc);
    return;
  }
  if(RG.bubble) return;                      /* 钉住中的不受悬浮移开影响 */
  rgTipHide();
});

document.addEventListener('click',function(e){
  if(S.view!=='rogue'||!e.target||!e.target.closest) return;
  /* 弹层：backdrop 点击关闭（inner 卡不带 data-rgclose，事件不会冒泡到这里误关） */
  if(e.target.getAttribute&&e.target.getAttribute('data-rgclose')==='1'){
    RG.modal=null; rgPaintModal(); return;
  }
  var trow=e.target.closest('[data-rgtype]');
  if(trow){                                   /* 牌型行点开说明+示例牌（P6-2） */
    var tt=trow.getAttribute('data-rgtype');
    RG.typeOpen=(RG.typeOpen===tt)?null:tt;
    rgPaintModal();
    return;
  }
  var jb=e.target.closest('[data-rgj]');
  if(jb){
    rgTipToggle(jb.getAttribute('data-rgj'), jb);
    return;
  }
  if(RG.bubble){ RG.bubble=null; rgTipHide(); }
  var card=e.target.closest('[data-rgk]');
  if(card&&!card.disabled&&!RG.pending&&!RG.anim&&RG.st&&RG.st.phase==='blind'){
    var k=Number(card.getAttribute('data-rgk')), i=RG.sel.indexOf(k);
    if(i>=0) RG.sel.splice(i,1);                /* 再点已选卡即取消（B.3.1） */
    else if(RG.sel.length<5) RG.sel.push(k);
    else{ rgMsg('一手最多出 5 张',true); return; }
    RG.bubble=null; rgTipHide();
    /* P6.7 #4：原地 toggle class（整块重建会丢元素身份，CSS 过渡无从播起）；
       抬升/压暗/蓝环全由 .rg2-card.sel 与 :has 规则驱动，这里只翻类 + 刷计分区 */
    card.classList.toggle('sel', RG.sel.indexOf(k)>=0);
    card.setAttribute('aria-pressed', RG.sel.indexOf(k)>=0 ? 'true' : 'false');
    rgPaintCalc();
    var pb=document.querySelector('#view-rogue [data-rgact="play"]');
    if(pb) pb.disabled=!RG.sel.length||RG.st.hands<=0||RG.pending||RG.anim;
    var db=document.querySelector('#view-rogue [data-rgact="discard"]');
    if(db) db.disabled=!RG.sel.length||RG.st.discards<=0||RG.pending||RG.anim;
    card.focus({preventScroll:true});
    return;
  }
  var up=e.target.closest('[data-rgup]');
  if(up&&!up.disabled){ rgShopAct('upgrade',up.getAttribute('data-rgup'),up); return; }
  var b=e.target.closest('[data-rgact]');
  if(!b||b.disabled||RG.pending||RG.anim) return;
  var act=b.getAttribute('data-rgact');
  if(act==='play') rgPlay();
  else if(act==='discard') rgDiscard();
  else if(act==='new') rgNew();
  else if(act==='types'||act==='deckmx') rgOpenModal(act);   /* P6-2/P6-4 弹层 */
  else if(act==='dex') rgOpenDex();                          /* P6-3 收藏图鉴 */
  else if(act==='closemodal'){ RG.modal=null; rgPaintModal(); }
  else if(act==='sort'){
    RG.sort=RG.sort==='rank'?'suit':'rank';     /* 纯前端排序，不影响服务端（B.2） */
    rgPaint();
  }
  else rgShopAct(act,b.getAttribute('data-rgarg'),b);
});


/* v2：键盘快捷键（低成本高收益，PC 端看参考图打牌顺手很多） */
document.addEventListener('keydown',function(e){
  if(S.view!=='rogue'||RG.pending||RG.anim) return;
  if(e.target&&/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
  if(e.key==='Escape'&&RG.modal){ RG.modal=null; rgPaintModal(); return; }
  if(RG.modal||!RG.st||RG.st.phase!=='blind') return;
  var k=e.key;
  if(k>='1'&&k<='8'){
    var hand=rgSortedHand(), c=hand[+k-1];
    if(!c) return;
    var key=rgCardKey(c), i=RG.sel.indexOf(key);
    if(i>=0) RG.sel.splice(i,1);
    else if(RG.sel.length<5) RG.sel.push(key);
    else { rgMsg('一手最多出 5 张',true); return; }
    rgPaint(); e.preventDefault(); return;
  }
  if(k==='Enter'){ if(RG.sel.length){ e.preventDefault(); rgPlay(); } }
  else if(k==='d'||k==='D'){ if(RG.sel.length){ e.preventDefault(); rgDiscard(); } }
  else if(k==='s'||k==='S'){ RG.sort=RG.sort==='rank'?'suit':'rank'; rgPaint(); }
});

/* ---------- 进视图唯一入口（boot.js showView 调）----------
 * 断线恢复（B.3.5）：有 token 快照 → GET 一次性拉取，按 phase 整卡重建（数字直跳终值不播动画）；
 * 失败/过期 → 清快照回开局页。切走视图零请求（B.7.1，不做 soloAbandon）。 */
export function renderRogue(){
  rgFxClear();
  document.body.classList.add('rg2-live');
  RG.lastDealKey=null;
  RG.played=null; RG.anim=false; RG.pending=false; RG.bubble=null; rgTipHide(); RG.upgOpen=true; RG.hold=null;
  RG.playBase=null;
  RG.modal=null; RG.typeOpen=null; RG.dexLoading=false;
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
