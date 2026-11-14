/* rogue_preview.js — 选牌预览纯函数（P6-1，2026-11-14）
 * 规格来源：docs/ROGUE-PLAN.md §5（算分顺序冻结 + 语义 pin）+ 附录 B（A18 非权威预览）。
 * 纪律：**零 import**（G7 前提：node 直接 import 本文件做对拍，浏览器端 rogue.js 也只
 * import 本文件的导出）；零 I/O、零 DOM、零网络——输入纯数据、输出纯数据。
 *
 * 权威口径：预览只是「出牌前的本地参考」，权威结算永远是服务端 play 回包（B.3.2）。
 * 确定性触发全精确（static / hand_contains / card_scored / held_card / scaler /
 * growth 现值 / retrigger / score_all / held_lowest_mult / target 判定）；近似项
 * （chance 概率、random 随机）不进分数、只进 notes 并标注——「宁可缺省也不要猜」。
 *
 * rgPreview(st, selIdx) 输入输出：
 *   st     state 片段（全部字段可缺省，缺了就按冻结表/0 兜底，缺 eff 的小丑跳过）：
 *     hand          [{r,s}...]  当前手牌（selIdx 是它的 0 起下标）
 *     handLevels    {<type>:{chips,mult}}  9 型现值（含升级加成；缺省用 §0 基础表）
 *     jokers        [{id, g:[growth现值], eff:{...rogue_jokers.json 结构化条目}, name?}...]
 *     hands         剩余出牌手数（出牌结算时先扣 1，故 hands_left scaler 用 hands-1）
 *     discards      剩余弃牌次数（play 不动它）
 *     money         现金（money scaler / chance 期望用）
 *     deckLeft      牌堆剩余张数（deck_left scaler）
 *     handTypeCounts {<type>:n} 本局各牌型已打次数（不含本手；本手 +1 与服务端同序）
 *     curTarget     当前关目标（target 类卡用：hand_type 为型串 / rank 为点数 int）
 *     boss          P7-2 当前 Boss 词条 {id,name,desc,effect,param}（非 Boss 关
 *                   null/缺省）：effect=arm/flint 修正本手计分的等级筹码与倍率；
 *                   eye/mouth/psychic 只做可出判定（rgBossBlocked），不改分
 *     blindTypes    P7-2 本关已打过的牌型 [type...]（The Eye / The Mouth 判定）
 *   selIdx [int...] 选中的手牌下标（出牌序 = 手牌左→右序，与服务端 _resolve_cards
 *          升序归一一致；重复/越界忽略）
 *   输出   {handType, level:{chips,mult}, base, cardChips, cardOnly, jokerChips,
 *           chips, mult, score, notes:[string...]}
 *          score = chips × mult（全整数）；base = 牌型基础筹码（含等级加成），
 *          cardChips = chips − base（兼容旧口径），cardOnly = 计分牌面合计
 *          （含 retrigger），jokerChips = 小丑/持有类筹码合计（P7-3 三段展示；
 *          base + cardOnly + jokerChips = chips）。
 */

/* ---------- §0 冻结数值表（与 gq/games/rogue_core.py 逐字同步，改动两处一起改） ---------- */
var RG_BASE = {
  high_card:      [5, 1],
  pair:           [10, 2],
  two_pair:       [20, 2],
  trips:          [30, 3],
  straight:       [30, 4],
  flush:          [35, 4],
  full_house:     [40, 4],
  quads:          [60, 7],
  straight_flush: [100, 8]
};
var RG_TYPE_KEYS = ('high_card pair two_pair trips straight flush full_house quads '
  + 'straight_flush').split(' ');
var RG_FACE = [11, 12, 13];
var RG_EVEN = [10, 8, 6, 4, 2];   /* 语义 pin：even={2,4,6,8,10} */
var RG_ODD = [14, 9, 7, 5, 3];    /* 语义 pin：odd={3,5,7,9,14}（A 记奇数） */
var RG_UPGRADE_CHIPS = 10;        /* 升级牌型每级 +10 筹码（等级号推算用） */
var RG_TYPE_CN = { high_card:'高牌', pair:'对子', two_pair:'两对', trips:'三条',
  straight:'顺子', flush:'同花', full_house:'葫芦', quads:'四条', straight_flush:'同花顺' };

/* ---------- P7-2 Boss 词条（与 rogue_core._boss_fx / score_play 逐字同义） ----------
 * effect 词表引擎侧只认 arm / flint（本手计分修正）与 eye / mouth / psychic
 * （入口拒绝，rgBossBlocked）；water/manacle/wall/needle/tooth 不碰本手分。
 * 定义在 data/rogue_bosses.json，state.boss 由服务端下发。 */
function rgBossEff(st){
  var b = st && st.boss;
  return (b && b.effect) ? b : null;
}
/* 本手计分修正：The Arm 打出的牌型降 1 级计分（不低于基础表，即 L1 不再降）、
 * The Flint 基础筹码与倍率减半（向下取整）。临时降档不落盘，只算这一手，
 * 与 rogue_core.score_play 的 arm/flint 分支逐字同义。 */
function rgBossLevel(boss, htype, lv){
  if (!boss) return lv;
  var base = RG_BASE[htype] || [lv.chips, lv.mult];
  if (boss.effect === 'arm')
    return { chips: Math.max(base[0], lv.chips - RG_UPGRADE_CHIPS),
             mult: Math.max(base[1], lv.mult - 1) };
  if (boss.effect === 'flint')
    return { chips: Math.floor(lv.chips / 2), mult: Math.floor(lv.mult / 2) };
  return lv;
}
/* 入口拒绝判定（P7-2）：返回 null = 可出；否则返回带词条名的拒绝文案（与
 * rogue_core._boss_msg 逐字同义，服务端 play 回包是权威，这里只做提示）。 */
export function rgBossBlocked(st, selIdx){
  var boss = rgBossEff(st);
  if (!boss) return null;
  var hand = (st && st.hand) || [];
  var n = (selIdx || []).length;
  if (boss.effect === 'psychic')
    return n === 0 ? null : (n === 5 ? null : (boss.name + '：必须打满 5 张牌'));
  if (!n || n > 5 || !hand.length) return null;
  var seen = {}, order = [], i;
  var idxs = selIdx.slice().sort(function(a,b){ return a - b; });
  for (i = 0; i < idxs.length; i++){
    var k = idxs[i];
    if (typeof k === 'number' && k >= 0 && k < hand.length && !(k in seen)){
      seen[k] = 1; order.push(k);
    }
  }
  if (!order.length) return null;
  var played = order.map(function(x){ return hand[x]; });
  var htype = rgHandType(played)[0];
  var bt = (st && st.blindTypes) || [];
  if (boss.effect === 'eye' && bt.indexOf(htype) >= 0)
    return boss.name + '：本关每种牌型只能打一次（' + (RG_TYPE_CN[htype] || htype) + ' 已打过）';
  if (boss.effect === 'mouth' && bt.length && htype !== bt[0])
    return boss.name + '：本关只许打一种牌型（已定 ' + (RG_TYPE_CN[bt[0]] || bt[0]) + '）';
  return null;
}

function rgChipValue(r){ return r <= 10 ? r : (r <= 13 ? 10 : 11); }

/* ---------- 牌型判定（含 A 低顺；与 rogue_core.hand_type 逐字同义） ---------- */
function rgHandType(cards){
  var n = cards.length, i, rs = [], counts = {}, byRank = {};
  for (i = 0; i < n; i++){
    rs.push(cards[i].r);
    counts[cards[i].r] = (counts[cards[i].r] || 0) + 1;
    (byRank[cards[i].r] = byRank[cards[i].r] || []).push(i);
  }
  rs.sort(function(a,b){ return a - b; });
  var flush = n === 5 && cards.every(function(c){ return c.s === cards[0].s; });
  var straight = false;
  if (n === 5 && rs.length === 5 && rs[4] !== rs[0]){
    var distinct = true;
    for (i = 1; i < 5; i++) if (rs[i] === rs[i-1]) distinct = false;
    if (distinct && (rs[4] - rs[0] === 4 ||
        (rs[0] === 2 && rs[1] === 3 && rs[2] === 4 && rs[3] === 5 && rs[4] === 14)))
      straight = true;                          /* A2345 低顺 */
  }
  var sizes = [], r;
  for (r in counts) sizes.push(counts[r]);
  sizes.sort(function(a,b){ return b - a; });
  function rankIdx(size){                       /* 该 size 组的全部下标 */
    var out = [];
    for (r in counts) if (counts[r] === size)
      out = out.concat(byRank[r]);
    return out.sort(function(a,b){ return a - b; });
  }
  var hi = 0;
  for (i = 1; i < n; i++) if (cards[i].r > cards[hi].r) hi = i;   /* 高牌取最大点，同点靠左 */
  if (straight && flush) return ['straight_flush', [0,1,2,3,4]];
  if (sizes[0] === 4)    return ['quads', rankIdx(4)];
  if (sizes[0] === 3 && sizes[1] === 2) return ['full_house', [0,1,2,3,4]];
  if (flush)             return ['flush', [0,1,2,3,4]];
  if (straight)          return ['straight', [0,1,2,3,4]];
  if (sizes[0] === 3)    return ['trips', rankIdx(3)];
  var pairs = 0;
  for (r in counts) if (counts[r] >= 2) pairs++;
  if (pairs >= 2)       return ['two_pair', rankIdx(2)];
  if (sizes[0] === 2)   return ['pair', rankIdx(2)];
  return ['high_card', [hi]];
}

/* ---------- 单牌 / 牌组条件（与 rogue_core.card_match / contains 同义） ---------- */
function rgCardMatch(c, cond){
  if (cond == null) return true;
  var r = c.r;
  if (cond === 'face')  return RG_FACE.indexOf(r) >= 0;
  if (cond === 'even')  return RG_EVEN.indexOf(r) >= 0;
  if (cond === 'odd')   return RG_ODD.indexOf(r) >= 0;
  if (cond.indexOf('rank_any:') === 0)
    return rgIntList(cond.slice(9)).indexOf(r) >= 0;
  if (cond.indexOf('rank:') === 0)
    return rgIntList(cond.slice(5)).indexOf(r) >= 0;
  if (cond.indexOf('suit:') === 0) return c.s === parseInt(cond.slice(5), 10);
  return false;
}
function rgIntList(s){
  var out = [], parts = s.split(','), i;
  for (i = 0; i < parts.length; i++)
    if (parts[i] !== '') out.push(parseInt(parts[i], 10));
  return out;
}
function rgContains(cards, cond){
  if (cond == null) return true;
  if (cond.indexOf('cards_le:') === 0)
    return cards.length <= parseInt(cond.slice(9), 10);
  var counts = {}, i;
  for (i = 0; i < cards.length; i++)
    counts[cards[i].r] = (counts[cards[i].r] || 0) + 1;
  var r, two = 0, mx = 0;
  for (r in counts){ if (counts[r] >= 2) two++; if (counts[r] > mx) mx = counts[r]; }
  if (cond === 'pair')     return mx >= 2;
  if (cond === 'two_pair') return two >= 2;
  if (cond === 'trips')    return mx >= 3;
  if (cond === 'quads')    return mx >= 4;
  if (cond === 'straight' || cond === 'flush' || cond === 'full_house'
      || cond === 'straight_flush'){
    if (cards.length < 5) return false;
    var t = rgHandType(cards)[0];
    return t === cond || ((cond === 'straight' || cond === 'flush')
      && t === 'straight_flush');
  }
  return false;
}
function rgStaticCondOk(st, played, cond){
  if (cond == null) return true;
  if (cond === 'discards_zero') return (st.discards || 0) === 0;
  return rgContains(played, cond);
}

/* ---------- growth 现值贡献（clamp ≥0；与 rogue_core._growth_contrib 同义） ----------
 * 贡献 kind 取 growth 首项 op[0]；Σg 衰到「static 同 kind 之和 + Σg ≥ 0」为地板。 */
function rgGrowthContrib(jk, eff){
  var gdef = eff.growth;
  if (!gdef || !gdef.length) return null;
  var g = jk.g || [], v = 0, i;
  for (i = 0; i < g.length; i++) v += (g[i] || 0);
  var kind = gdef[0].op[0], floor = 0;
  var ops = eff.ops || [];
  for (i = 0; i < ops.length; i++) if (ops[i][0] === kind) floor -= ops[i][1];
  if (v <= floor) return floor >= 0 ? null : [kind, floor];
  return v ? [kind, v] : null;
}
/* reset_on:"face_scored"：本手计分含人头牌 → 清零且当手不贡献（Ride the Bus） */
function rgGrowthResets(eff, played, scoring){
  var gdef = eff.growth || [], i, hasReset = false;
  for (i = 0; i < gdef.length; i++)
    if (gdef[i].reset_on === 'face_scored') hasReset = true;
  if (!hasReset) return false;
  for (i = 0; i < scoring.length; i++)
    if (RG_FACE.indexOf(played[scoring[i]].r) >= 0) return true;
  return false;
}

/* ---------- scaler 取值（与 rogue_core._scaler_val 同义 + play 先扣手口径） ---------- */
function rgScalerVal(st, eff, htype, nJokers){
  switch (eff.key){
    case 'hands_left':      return (st.hands || 0) - 1;   /* play_hand 先扣 1 再算分 */
    case 'discards_left':   return st.discards || 0;
    case 'money':           return st.money || 0;
    case 'joker_count':     return nJokers;               /* 语义 pin：含自身 */
    case 'deck_left':       return st.deckLeft || 0;
    case 'hand_type_plays':                               /* 服务端先计数再算分 → 含本手 */
      return (((st.handTypeCounts || {})[htype]) || 0) + 1;
    default: return 0;
  }
}

function rgFireOps(eff, cur){
  /* 应用一组 ops（chips/mult/xmult 精确；money 词表不进本手分，从不影响预览数值） */
  var ops = eff.ops || [], i, op, k, n;
  for (i = 0; i < ops.length; i++){
    op = ops[i]; k = op[0]; n = op[1];
    if (k === 'chips')      cur.chips += n;
    else if (k === 'mult')  cur.mult += n;
    else if (k === 'xmult') cur.mult *= n;
  }
}

/* ---------- 主入口：rgPreview(st, selIdx) ---------- */
export function rgPreview(st, selIdx){
  st = st || {};
  var hand = st.hand || [];
  /* 出牌序 = 手牌左→右序（服务端 _resolve_cards 升序归一），去重去越界 */
  var sel = {}, order = [], i;
  var idxs = (selIdx || []).slice().sort(function(a,b){ return a - b; });
  for (i = 0; i < idxs.length; i++){
    var k = idxs[i];
    if (typeof k === 'number' && k >= 0 && k < hand.length && !(k in sel)){
      sel[k] = 1; order.push(k);
    }
  }
  if (!order.length) return null;

  var played = order.map(function(x){ return hand[x]; });
  var det = rgHandType(played);
  var htype = det[0];
  var base = RG_BASE[htype];
  var bossEff = rgBossEff(st);
  var lv = rgBossLevel(bossEff, htype,
    (st.handLevels && st.handLevels[htype]) || { chips: base[0], mult: base[1] });
  var cur = { chips: lv.chips, mult: lv.mult };
  var notes = [];
  var jks = st.jokers || [];

  function effOf(jk){ return (jk && jk.eff) || null; }

  /* scoring 集：组成牌型的牌；Splash（score_all）放开为全部 */
  var scoring = det[1].slice();
  var anySplash = false;
  for (i = 0; i < jks.length; i++){
    var e0 = effOf(jks[i]);
    if (e0 && e0.score_all){ anySplash = true; break; }
  }
  if (anySplash){ scoring = []; for (i = 0; i < played.length; i++) scoring.push(i); }
  var scoringSet = {};
  scoring.forEach(function(x){ scoringSet[x] = 1; });

  /* ===== 第 1 段：出牌牌面左→右（每张先面值，再小丑槽左→右 card_scored；
     首张计分牌按 retrigger 次数同序复跑，含其 card_scored 小丑，chance 不重掷） ===== */
  var firstScored = scoring.length ? scoring.slice().sort(function(a,b){ return a-b; })[0] : -1;
  var firstFace = -1;
  for (i = 0; i < scoring.length; i++){
    var c0 = played[scoring[i]];
    if (RG_FACE.indexOf(c0.r) >= 0){ firstFace = scoring[i]; break; }
  }
  var rts = [];
  for (i = 0; i < jks.length; i++){
    var eR = effOf(jks[i]);
    if (eR && eR.retrigger)
      rts.push({ slot: i, times: eR.retrigger.times || 1,
                 on: eR.retrigger.on || 'first_scored' });
  }
  var expectMoney = [];          /* chance 类期望进 notes，不进分 */
  var cardSum = 0;               /* 计分牌面合计（含 retrigger 复跑；P7-3 三段展示用） */
  function scoreOne(ci){
    var cv = rgChipValue(played[ci].r);
    cur.chips += cv;
    cardSum += cv;
    for (var s = 0; s < jks.length; s++){
      var ef = effOf(jks[s]);
      if (!ef || ef.trigger !== 'card_scored') continue;
      var cond = ef.cond;
      if (cond === 'face_first'){
        if (RG_FACE.indexOf(played[ci].r) < 0) continue;
        if (ci !== firstFace) continue;           /* 复跑同卡仍算首个（红队定稿） */
      } else if (!rgCardMatch(played[ci], cond)) continue;
      rgFireOps(ef, cur);
    }
  }
  for (i = 0; i < played.length; i++){
    if (!(i in scoringSet)) continue;
    scoreOne(i);
    for (var t = 0; t < rts.length; t++){
      var rt = rts[t];
      if (i !== (rt.on === 'first_scored' ? firstScored : firstFace)) continue;
      for (var x = 0; x < rt.times; x++) scoreOne(i);
    }
    /* chance on card_scored：每张计分匹配牌掷一次（money，进期望 notes） */
    for (var s2 = 0; s2 < jks.length; s2++){
      var ef2 = effOf(jks[s2]);
      if (!ef2 || !ef2.chance) continue;
      var ch = ef2.chance;
      if ((ch.on || 'card_scored') !== 'card_scored') continue;
      if (ch.cond && !rgCardMatch(played[i], ch.cond)) continue;
      expectMoney.push({ slot: s2, name: jks[s2].name || jks[s2].id,
                         money: (ch.money || 0) / (ch.denom || 1) });
    }
  }

  /* ===== 第 2 段：小丑槽左→右（static / hand_contains / scaler / growth 现值 /
     random）——xmult 与加法 op 的先后按槽序，与冻结一致 ===== */
  for (i = 0; i < jks.length; i++){
    var jk = jks[i], ef = effOf(jk);
    if (!ef) continue;
    var nm = jk.name || jk.id || ('槽位' + (i + 1));
    var trig = ef.trigger;
    if (trig === 'static'){
      if (rgStaticCondOk(st, played, ef.cond)) rgFireOps(ef, cur);
    } else if (trig === 'hand_contains'){
      if (rgContains(played, ef.cond)) rgFireOps(ef, cur);
    } else if (trig === 'scaler'){
      var val = rgScalerVal(st, ef, htype, jks.length);
      if (ef.cond === 'discards_zero'){
        if (val === 0) rgFireOps(ef, cur, i, notes);
      } else {
        var factor = Math.floor(Math.max(val, 0) / (ef.div || 1));
        if (factor){
          /* scaler 按 factor 复跑 ops（money 类不进分） */
          var opsS = ef.ops || [], o;
          for (o = 0; o < opsS.length; o++){
            var kk = opsS[o][0], nn = opsS[o][1] * factor;
            if (kk === 'chips') cur.chips += nn;
            else if (kk === 'mult') cur.mult += nn;
            else if (kk === 'xmult') cur.mult *= nn;
            else if (kk === 'money')
              expectMoney.push({ slot: i, name: nm, money: nn });
          }
        }
      }
    }
    /* growth 现值（无 trigger 的纯成长卡也在此贡献） */
    var gc = rgGrowthContrib(jk, ef);
    if (gc && !rgGrowthResets(ef, played, scoring)){
      if (gc[0] === 'chips') cur.chips += gc[1];
      else cur.mult += gc[1];
    }
    /* random（Misprint）：闭区间均匀 → 不进分，notes 标区间「~」 */
    if (ef.random){
      var lo = ef.random.lo || 0, hiRnd = ef.random.hi || 0;
      if (hiRnd >= lo){
        notes.push(nm + ' +' + lo + '~' + hiRnd +
          (ef.random.op === 'chips' ? ' 筹码' : ' 倍率') + '（随机 ~）');
      }
    }
  }

  /* ===== 第 3 段：手牌持有类（held_card / held_lowest_mult，小丑槽左→右） ===== */
  var heldIdx = [];
  for (i = 0; i < hand.length; i++) if (!(i in sel)) heldIdx.push(i);
  for (i = 0; i < jks.length; i++){
    var jk2 = jks[i], ef2 = effOf(jk2);
    if (!ef2) continue;
    if (ef2.trigger === 'held_card'){
      for (var h = 0; h < heldIdx.length; h++){
        if (rgCardMatch(hand[heldIdx[h]], ef2.cond))
          rgFireOps(ef2, cur);
      }
    }
    if (ef2.held_lowest_mult != null && heldIdx.length){
      var mi = heldIdx[0];
      for (h = 1; h < heldIdx.length; h++)
        if (hand[heldIdx[h]].r < hand[mi].r) mi = heldIdx[h];   /* 同点取最左 */
      cur.mult += ef2.held_lowest_mult * hand[mi].r;            /* A=14→+28 */
    }
  }

  /* ===== 近似 / 到账备注（notes）===== */
  /* chance 类期望（不进分）：card_scored 每手期望 + held 关底期望 */
  for (i = 0; i < jks.length; i++){
    var jk3 = jks[i], ef3 = effOf(jk3);
    if (!ef3 || !ef3.chance) continue;
    var ch3 = ef3.chance, nm3 = jk3.name || jk3.id || ('槽位' + (i + 1));
    if ((ch3.on || 'card_scored') === 'card_scored'){
      var m = 0;
      for (var q = 0; q < expectMoney.length; q++)
        if (expectMoney[q].slot === i) m += expectMoney[q].money;
      if (m) notes.push(nm3 + ' 期望 +$' + rgRound1(m) + '（期望 ~）');
    } else if (ch3.on === 'held'){
      var hits = 0;
      for (var h2 = 0; h2 < hand.length; h2++)
        if (!ch3.cond || rgCardMatch(hand[h2], ch3.cond)) hits++;
      var em = hits * (ch3.money || 0) / (ch3.denom || 1);
      if (em) notes.push(nm3 + ' 关底期望 +$' + rgRound1(em) + '（期望 ~）');
    }
  }
  /* target 类（money，出牌/弃牌后到账）：用 st.curTarget 判定（实测契约：
     curTarget={handType:'..', rank:n} 双值都在，按 target.kind 取用；容错旧串形） */
  var tgt = st.curTarget;
  var tgtHT = (tgt && typeof tgt === 'object') ? tgt.handType : tgt;
  var tgtRank = (tgt && typeof tgt === 'object') ? tgt.rank : null;
  for (i = 0; i < jks.length; i++){
    var jk4 = jks[i], ef4 = effOf(jk4);
    if (!ef4 || !ef4.target) continue;
    var t4 = ef4.target, nm4 = jk4.name || jk4.id || ('槽位' + (i + 1));
    if (t4.kind === 'hand_type' && tgtHT === htype)
      notes.push(nm4 + ' 本手命中目标 +$' + (t4.money || 0) + '（出牌后到账）');
    else if (t4.kind === 'rank' && tgtRank != null)
      notes.push(nm4 + ' 本关目标点数 ' + tgtRank + '（弃牌命中才到账，不计本手）');
  }
  /* round_end 类是关底结算（不进本手分），只对「有 money 词表」的提示到账口径 */
  for (i = 0; i < jks.length; i++){
    var ef5 = effOf(jks[i]);
    if (ef5 && ef5.trigger === 'round_end'){
      var nm5 = jks[i].name || jks[i].id || ('槽位' + (i + 1));
      notes.push(nm5 + ' 关底结算，不计入本手');
      break;
    }
  }

  /* 全整数（chance/money 类从未进分，这里天然是整数）。
   * base/cardChips（T1 分解式展示，2026-11-14）：base = 牌型基础筹码（含等级加成），
   * cardChips = chips − base；注意小丑 chips 加成也落在 cardChips 里（口径就是差值）。 */
  var score = Math.round(cur.chips) * Math.round(cur.mult);
  return { handType: htype,
           level: { chips: lv.chips, mult: lv.mult },
           base: Math.round(lv.chips),
           cardChips: Math.round(cur.chips) - Math.round(lv.chips),
           cardOnly: Math.round(cardSum),
           jokerChips: Math.round(cur.chips) - Math.round(lv.chips) - Math.round(cardSum),
           chips: Math.round(cur.chips), mult: Math.round(cur.mult),
           score: score, notes: notes };
}

/* ── 旧「不剧透」预览（rgPreviewBase，2026-11-14 早期口径）────────────
 * P7-3 用户反馈后，rogue.js 的选牌预览已切到上面的 rgPreview 全确定性口径
 * （含小丑筹码/倍率）；本函数保留为兜底与历史对拍/文档引用，不再由 UI 主路径
 * 调用。只算「牌型等级筹码 + 计分牌面筹码」×「牌型等级倍率」，不应用任何
 * 小丑 / 增益。与 score_play 的 hand 段 + _card_pass 的面值部分一致（不含
 * card_scored 小丑、不含 joker/held 段）。返回形状与 rgPreview 相同，notes
 * 恒空。score_all（Splash）只放开「哪些牌计面值」，仍然不算小丑效果。 */
export function rgPreviewBase(st, selIdx){
  st = st || {};
  var hand = st.hand || [];
  var seen = {}, order = [], i;
  var idxs = (selIdx || []).slice().sort(function(a, b){ return a - b; });
  for (i = 0; i < idxs.length; i++){
    var k = idxs[i];
    if (typeof k === 'number' && k >= 0 && k < hand.length && !(k in seen)){
      seen[k] = 1; order.push(k);
    }
  }
  if (!order.length) return null;
  var played = order.map(function(x){ return hand[x]; });
  var det = rgHandType(played), htype = det[0];
  var base = RG_BASE[htype];
  var lv = rgBossLevel(rgBossEff(st), htype,
    (st.handLevels && st.handLevels[htype]) || { chips: base[0], mult: base[1] });
  var chips = lv.chips, mult = lv.mult;
  var scoring = {};
  (det[1] || []).forEach(function(x){ scoring[x] = 1; });
  var splash = (st.jokers || []).some(function(j){
    return !!(j && j.eff && j.eff.score_all);
  });
  for (i = 0; i < played.length; i++){
    if (splash || (i in scoring)) chips += rgChipValue(played[i].r);
  }
  /* base/cardChips（T1 分解式展示）：预览不剧透小丑，cardChips 恰 = 计分牌面值合计 */
  return { handType: htype,
           level: { chips: lv.chips, mult: lv.mult },
           base: lv.chips,
           cardChips: Math.round(chips) - lv.chips,
           chips: Math.round(chips), mult: Math.round(mult),
           score: Math.round(chips) * Math.round(mult), notes: [] };
}

function rgRound1(v){
  /* 期望值展示：整数照常，.5 一位小数 */
  v = Math.round(v * 10) / 10;
  return (v % 1 === 0) ? String(v) : v.toFixed(1);
}

/* 牌型等级号（升级牌型 +10 筹码/级 → 等级 = (现chips−基础)/10 + 1） */
export function rgLevelNum(htype, levelChips){
  var base = RG_BASE[htype];
  if (!base) return 1;
  return Math.round(((levelChips || base[0]) - base[0]) / RG_UPGRADE_CHIPS) + 1;
}

/* 9 牌型键序（面板降序展示用：大到小） */
export function rgTypeOrder(){ return ['straight_flush','quads','full_house','flush',
  'straight','trips','two_pair','pair','high_card']; }

/* 商店专属控件（小丑「卖」按钮等）的显示条件（P7-3 用户实报：
   Boss 关达标瞬间 RG.st 已是 phase='shop'，但画面还冻结在盲注帧，卖按钮漏出）。
   只有「当前显示的就是商店画面」才允许：phase=shop 且不在出牌/击破动画
   （anim/played）、不在提现屏（cashing）。纯函数，node 可测。 */
export function rgShopChrome(st, anim, played, cashing){
  return !!(st && st.phase === 'shop' && !anim && !played && !cashing);
}
