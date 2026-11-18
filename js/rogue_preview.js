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
 *     hand          [{r,s,enh?,seal?,ed?}...]  当前手牌（selIdx 是它的 0 起下标；
 *                   增强/蜡封/版本字段由服务端下发，缺省普通牌）
 *     handLevels    {<type>:{chips,mult}}  9 型现值（含升级加成；缺省用 §0 基础表）
 *     jokers        [{id, g:[growth现值], eff:{...rogue_jokers.json 结构化条目},
 *                     ed?:'foil'|'holo'|'poly'|'negative', name?}...]
 *     edefs         P7-4 增强/版本/蜡封定义 {enhancements,editions,seals}；缺省
 *                   用本文件内建兜底（数值与 data/rogue_enhancements.json 同）
 *     jokerCap      有效小丑槽（= 5+负片数量；预览不计分只用容量，可缺省）
 *     hands         剩余出牌手数（出牌结算时先扣 1，故 hands_left scaler 用 hands-1）
 *     discards      剩余弃牌次数（play 不动它）
 *     money         现金（money scaler / chance 期望用）
 *     deckLeft      牌堆剩余张数（deck_left scaler）
 *     handTypeCounts {<type>:n} 本局各牌型已打次数（不含本手；本手 +1 与服务端同序）
 *     rerolls       P8 本局累计商店重掷次数（Flash Card scaler）
 *     glassBroken   P8 本局累计碎玻璃张数（Glass Joker 乘区成长）
 *     jokersSold    P8 本局累计卖出小丑张数（Campfire 乘区成长）
 *     blindNo       当前盲注 0/1/2（P9 Matador 的 boss_blind cond）
 *     cardsRemoved  P9 本局已永久销毁牌数（Erosion scaler）
 *     luckyTriggers P9 本局累计 Lucky 成功触发次数（Lucky Cat 乘区成长）
 *     packsSkipped  P10a 本局跳过补充包次数（Red Card scaler）
 *     tarotsUsed    P10a 本局使用塔罗次数（Fortune Teller scaler）
 *     curTarget     当前关目标（target 类卡用：hand_type 为型串 / rank 为点数 int）
 *     boss          P7-2 当前 Boss 词条 {id,name,desc,effect,param}（非 Boss 关
 *                   null/缺省）：effect=arm/flint 修正本手计分的等级筹码与倍率；
 *                   eye/mouth/psychic 只做可出判定（rgBossBlocked），不改分；
 *                   P8 debuff_suit/debuff_face 削弱牌不计值不触发（仍参与牌型）
 *     blindTypes    P7-2 本关已打过的牌型 [type...]（The Eye / The Mouth 判定）
 *   selIdx [int...] 选中的手牌下标（出牌序 = 手牌左→右序，与服务端 _resolve_cards
 *          升序归一一致；重复/越界忽略）
 *   输出   {handType, level:{chips,mult}, base, cardChips, cardOnly, jokerChips,
 *           chips, mult, bp, score, notes:[string...]}
 *          P8：分数级乘区累积在 bp（初始 10000 = ×1.0），
 *          score = chips × mult × bp // 10000（全整数，一次取整）；
 *          base = 牌型基础筹码（含等级加成），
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
  straight_flush: [100, 8],
  five_of_a_kind: [120, 12],
  flush_house:    [140, 14],
  flush_five:     [160, 16]
};
var RG_TYPE_KEYS = ('high_card pair two_pair trips straight flush full_house quads '
  + 'straight_flush five_of_a_kind flush_house flush_five').split(' ');
var RG_FACE = [11, 12, 13];
var RG_EVEN = [10, 8, 6, 4, 2];   /* 语义 pin：even={2,4,6,8,10} */
var RG_ODD = [14, 9, 7, 5, 3];    /* 语义 pin：odd={3,5,7,9,14}（A 记奇数） */
var RG_UPGRADE_CHIPS = 10;        /* 升级牌型每级 +10 筹码（等级号推算用） */
var RG_TYPE_CN = { high_card:'高牌', pair:'对子', two_pair:'两对', trips:'三条',
  straight:'顺子', flush:'同花', full_house:'葫芦', quads:'四条', straight_flush:'同花顺',
  five_of_a_kind:'五条', flush_house:'同花葫芦', flush_five:'同花五条' };

/* ---------- P7-4 增强 / 版本 / 蜡封（与 data/rogue_enhancements.json 逐字同步；
 * 服务端 state.edefs 是权威，这里是旧回包/缺字段时的兜底，数值改动两处一起改） ----------
 * effect 词表与 rogue_core 一致：chips / mult / xmult / wild / glass / steel /
 * stone / gold_held / lucky / seal_gold / seal_red / seal_blue / seal_purple /
 * negative。预览只吃确定性部分（Bonus/Mult/Glass/Stone/版本/红封复跑/钢铁持有），
 * 概率类（Lucky 双掷、玻璃破碎、蓝/紫封到账）只进 notes 不进分。 */
var RG_ENH_EFF = {
  bonus:  { effect:'chips',  param:{ chips:30 } },
  mult:   { effect:'mult',   param:{ mult:4 } },
  wild:   { effect:'wild',   param:{} },
  glass:  { effect:'glass',  param:{ xmult:2, destroy:4 } },
  steel:  { effect:'steel',  param:{ xmult:1.5 } },
  stone:  { effect:'stone',  param:{ chips:50 } },
  gold:   { effect:'gold_held', param:{ money:3 } },
  lucky:  { effect:'lucky',  param:{ mult:20, mult_denom:5, money:20, money_denom:15 } }
};
var RG_ED_EFF = {
  foil:     { effect:'chips',  param:{ chips:50 } },
  holo:     { effect:'mult',   param:{ mult:10 } },
  poly:     { effect:'xmult',  param:{ xmult:1.5 } },
  negative: { effect:'negative', param:{} }
};
var RG_SEAL_EFF = {
  gold:   { effect:'seal_gold',   param:{ money:3 } },
  red:    { effect:'seal_red',    param:{ times:1 } },
  blue:   { effect:'seal_blue',   param:{} },
  purple: { effect:'seal_purple', param:{} }
};
function rgEDef(st, kind, eid){
  var e = (st && st.edefs) || {};
  var d = (e[kind] || {})[eid];
  if (d && d.effect) return d;
  if (kind === 'enhancements') return RG_ENH_EFF[eid] || null;
  if (kind === 'editions') return RG_ED_EFF[eid] || null;
  if (kind === 'seals') return RG_SEAL_EFF[eid] || null;
  return null;
}
function rgIsStone(c){ return !!(c && c.enh === 'stone'); }
function rgIsWild(c){ return !!(c && c.enh === 'wild'); }
function rgCardSuits(c, smeared){
  if (rgIsStone(c)) return [];
  if (rgIsWild(c)) return smeared ? [0,1] : [0,1,2,3];
  return smeared ? [c.s % 2] : [c.s];   /* P9 Smeared：♥♦ 同组 1、♠♣ 同组 0 */
}
/* P9 Shortcut：跳点顺子（相邻点数差 1~2；A 可作 14 或 1；不允许重复点数）。
 * 与服务端 rogue_core._gap_straight 逐字同义。 */
function rgGapStraight(rs){
  var seen = {}, uniq = [], i;
  for (i = 0; i < rs.length; i++){
    if (!(rs[i] in seen)){ seen[rs[i]] = 1; uniq.push(rs[i]); }
  }
  if (uniq.length !== rs.length) return false;
  function ok(v){
    for (var k = 1; k < v.length; k++){
      var d = v[k] - v[k-1];
      if (d !== 1 && d !== 2) return false;
    }
    return true;
  }
  if (ok(rs)) return true;
  if (rs.indexOf(14) >= 0){
    var low = rs.map(function(x){ return x === 14 ? 1 : x; })
                .sort(function(a,b){ return a - b; });
    return ok(low);
  }
  return false;
}
/* P8 乘区基点数整数运算（与服务端 rogue_core._xmul_bp 同义）：
 * mult×pct/100 向下取整；1.5 → 150bp、2 → 200bp。分数级乘区用它累积 bp。 */
function rgXmulBp(mult, pct){ return Math.floor(mult * pct / 100); }
function rgXmulPct(x){ return Math.round(Number(x) * 100); }
/* P8 乘区落点（与服务端 _apply_xmult 同义）：pct%100==0 的整数倍率进
 * cur.mult（×2/×3），其余分数级倍率累积进 cur.bp（初始 10000 = ×1.0）。 */
function rgApplyXmul(cur, pct){
  pct = Math.round(Number(pct));
  if (pct % 100 === 0) cur.mult *= pct / 100;
  else cur.bp = rgXmulBp(cur.bp == null ? 10000 : cur.bp, pct);
}


/* ---------- P7-2 Boss 词条（与 rogue_core._boss_fx / score_play 逐字同义） ----------
 * effect 词表引擎侧只认 arm / flint（本手计分修正）与 eye / mouth / psychic
 * （入口拒绝，rgBossBlocked）；water/manacle/wall/needle/tooth 不碰本手分。
 * 定义在 data/rogue_bosses.json，state.boss 由服务端下发。
 * **muted = 本关已用静音键**：服务端 _boss_fx 第一步就 `if bossMuted: return {}`，
 * 这里必须同口径。漏了它就会「静音没用」——玩家实报（2026-11-18）：用了静音键、
 * 面板也写着「本关已用静音键失效」，但选 4 张牌仍被 The Psychic 挡成
 * 「必须打满 5 张」、出牌按钮直接灰掉；服务端其实早就放行了。 */
export function rgBossEff(st){
  var b = st && st.boss;
  if (b && b.muted) return null;
  return (b && b.effect) ? b : null;
}
/* P10b 全局开关（与 rogue_core._pareidolia / _double_odds 同义）：任一在场
 * 小丑的 eff 带 pareidolia / double_odds 即为真；不在场就是假（零污染）。 */
function rgPareidolia(st){
  var j = (st && st.jokers) || [];
  for (var i = 0; i < j.length; i++){
    var e = j[i] && j[i].eff;
    if (e && e.pareidolia) return true;
  }
  return false;
}
function rgDoubleOdds(st){
  var j = (st && st.jokers) || [];
  for (var i = 0; i < j.length; i++){
    var e = j[i] && j[i].eff;
    if (e && e.double_odds) return true;
  }
  return false;
}
/* P10b 概率判定（与服务端 _odds 同义）：命中 = raw % den < num×(1|2)。
 * 预览只用来算期望/展示，不掷真随机。 */
function rgOddsHit(raw, num, den, dbl){
  den = Math.max(1, Number(den) || 1);
  num = Math.max(1, Number(num) || 1) * (dbl ? 2 : 1);
  return (Number(raw) % den) < num;
}
function rgOddsTxt(den, dbl){
  return (dbl ? '2/' : '1/') + Math.max(1, Number(den) || 1);
}
/* 人头牌判定（P10b Pareidolia：faceAll=true 时所有非石头牌都是人头） */
function rgIsFace(c, faceAll){
  if (faceAll && !rgIsStone(c)) return true;
  return RG_FACE.indexOf(c.r) >= 0;
}
/* P8 削弱（与 rogue_core._is_debuffed 同义）：Goad/Head 按花色、Plant 按
 * 人头牌；石头永不削、万能视为任意花色被削。只影响数值/触发，不影响牌型。
 * P10b：Pareidolia 在场时 Plant 按「所有人头」削。 */
function rgDebuffed(st, c){
  if (c.Debuffed) return true;
  var boss = rgBossEff(st);
  if (!boss) return false;
  if (boss.effect === 'debuff_face')
    return !rgIsStone(c) && rgIsFace(c, rgPareidolia(st));
  if (boss.effect === 'debuff_suit'){
    if (rgIsStone(c)) return false;
    var s = Number((boss.param || {}).suit);
    return rgIsWild(c) || c.s === s;
  }
  return false;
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
/* 出牌限制词条的「0 分空过」判定（2026-11-17 用户拍板：The Eye 重复牌型 /
 * The Mouth 异型不再硬拒绝，改成能打、但本手 0 分）。返回 null = 正常计分；
 * 否则返回 {htype, why}，why 与 rogue_core._void_hand 下发的 voidReason 同义，
 * 预览直接显示 0 分 + 原因（不能先亮出 490 再变 0）。 */
export function rgHandVoid(st, selIdx){
  var boss = rgBossEff(st);
  if (!boss) return null;
  var eff = boss.effect;
  if (eff !== 'eye' && eff !== 'mouth') return null;
  var hand = (st && st.hand) || [];
  var n = (selIdx || []).length;
  if (!n || n > 5 || !hand.length) return null;
  for (var fi = 0; fi < (selIdx || []).length; fi++){
    if (hand[selIdx[fi]] && hand[selIdx[fi]].fd) return null;   /* 面朝下：点数未知 */
  }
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
  var anyFF = false, anySM = false, anySC = false;
  for (i = 0; i < (st.jokers || []).length; i++){
    var eFF = (st.jokers[i] && st.jokers[i].eff) || null;
    if (!eFF) continue;
    if (eFF.four_fingers) anyFF = true;
    if (eFF.smeared) anySM = true;
    if (eFF.shortcut) anySC = true;
  }
  var htype = rgHandType(played, anyFF, anySM, anySC)[0];
  var bt = (st && st.blindTypes) || [];
  if (eff === 'eye' && bt.indexOf(htype) >= 0)
    return { htype: htype, why: boss.name + '：本关每种牌型只能打一次（'
      + (RG_TYPE_CN[htype] || htype) + ' 已打过）—— 本手 0 分' };
  if (eff === 'mouth' && bt.length && htype !== bt[0])
    return { htype: htype, why: boss.name + '：本关只许打一种牌型（已定 '
      + (RG_TYPE_CN[bt[0]] || bt[0]) + '）—— 本手 0 分' };
  return null;
}
/* 入口拒绝判定（P7-2）：返回 null = 可出；否则返回带词条名的拒绝文案（与
 * rogue_core._boss_msg 逐字同义，服务端 play 回包是权威，这里只做提示）。
 * 2026-11-17：eye/mouth 不再拒绝（改 0 分空过，见 rgHandVoid），只剩 psychic
 * 的「必须打满 5 张」。 */
export function rgBossBlocked(st, selIdx){
  var boss = rgBossEff(st);
  if (!boss) return null;
  var hand = (st && st.hand) || [];
  var n = (selIdx || []).length;
  /* B8：选中集含面朝下的牌时不给词条建议（本地点数未知，判出来是假结论） */
  for (var fi = 0; fi < (selIdx || []).length; fi++){
    if (hand[selIdx[fi]] && hand[selIdx[fi]].fd) return null;
  }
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
  var anyFF = false, anySM = false, anySC = false;
  for (i = 0; i < (st.jokers || []).length; i++){
    var eFF = (st.jokers[i] && st.jokers[i].eff) || null;
    if (!eFF) continue;
    if (eFF.four_fingers) anyFF = true;
    if (eFF.smeared) anySM = true;
    if (eFF.shortcut) anySC = true;
  }
  /* eye/mouth 的「已打过 / 异型」不再拒绝出牌（改 0 分空过，见 rgHandVoid） */
  return null;
}

function rgChipValue(r){ return r <= 10 ? r : (r <= 13 ? 10 : 11); }

/* ---------- 牌型判定（含 A 低顺；与 rogue_core.hand_type 逐字同义）
 * P7-4：石头牌无点数无花色，不参与任何组合（顺/同花/对子…）；
 * 万能牌视为任意花色（参与同花），点数照常参与组合。
 * P9：smeared=♥♦/♠♣ 同花合并；shortcut=顺子可跳点（5 张仍需 5 张，
 * 与 fourFingers 同场时 4 张跳点顺也成立）。 ---------- */
function rgHandType(cards, fourFingers, smeared, shortcut){
  var n = cards.length, i, livePos = [], live = [], counts = {}, byRank = {};
  for (i = 0; i < n; i++){
    if (!rgIsStone(cards[i])){ livePos.push(i); live.push(cards[i]); }
  }
  var nlive = live.length;
  var four = !!fourFingers && n === 4 && nlive === 4;   /* P8 Four Fingers */
  var flush = false;
  if ((n === 5 && nlive === 5) || four){
    var common = rgCardSuits(live[0], smeared).slice();
    for (i = 1; i < nlive; i++){
      var sset = rgCardSuits(live[i], smeared), next = [], j;
      for (j = 0; j < common.length; j++)
        if (sset.indexOf(common[j]) >= 0) next.push(common[j]);
      common = next;
    }
    flush = common.length > 0;
  }
  var rs = [];
  for (i = 0; i < live.length; i++) rs.push(live[i].r);
  rs.sort(function(a,b){ return a - b; });
  var straight = false;
  if (n === 5 && nlive === 5 && rs.length === 5 && rs[4] !== rs[0]){
    var distinct = true;
    for (i = 1; i < 5; i++) if (rs[i] === rs[i-1]) distinct = false;
    if (distinct && (rs[4] - rs[0] === 4 ||
        (rs[0] === 2 && rs[1] === 3 && rs[2] === 4 && rs[3] === 5 && rs[4] === 14)))
      straight = true;                          /* A2345 低顺 */
    else if (distinct && shortcut && rgGapStraight(rs))
      straight = true;                          /* P9 Shortcut 跳点顺 */
  } else if (four && rs.length === 4 && rs[3] !== rs[0]){
    var d4 = true;
    for (i = 1; i < 4; i++) if (rs[i] === rs[i-1]) d4 = false;
    if (d4 && (rs[3] - rs[0] === 3 ||
        (rs[0] === 2 && rs[1] === 3 && rs[2] === 4 && rs[3] === 14)))
      straight = true;                          /* P8 4 张顺（A234 低顺） */
    else if (d4 && shortcut && rgGapStraight(rs))
      straight = true;                          /* Four Fingers + Shortcut */
  }
  for (i = 0; i < live.length; i++){
    counts[live[i].r] = (counts[live[i].r] || 0) + 1;
    (byRank[live[i].r] = byRank[live[i].r] || []).push(livePos[i]);
  }
  var sizes = [], r;
  for (r in counts) sizes.push(counts[r]);
  sizes.sort(function(a,b){ return b - a; });
  function rankIdx(size){                       /* 该 size 组的全部下标（原数组位） */
    var out = [];
    for (r in counts) if (counts[r] === size)
      out = out.concat(byRank[r]);
    return out.sort(function(a,b){ return a - b; });
  }
  var all = [];
  for (i = 0; i < n; i++) all.push(i);
  if (straight && flush) return ['straight_flush', all];
  if (sizes[0] === 5) return [flush ? 'flush_five' : 'five_of_a_kind', all];
  if (sizes[0] === 3 && sizes[1] === 2 && flush) return ['flush_house', all];
  if (sizes[0] === 4)    return ['quads', rankIdx(4)];
  if (sizes[0] === 3 && sizes[1] === 2) return ['full_house', all];
  if (flush)             return ['flush', all];
  if (straight)          return ['straight', all];
  if (sizes[0] === 3)    return ['trips', rankIdx(3)];
  var pairs = 0;
  for (r in counts) if (counts[r] >= 2) pairs++;
  if (pairs >= 2)       return ['two_pair', rankIdx(2)];
  if (sizes[0] === 2)   return ['pair', rankIdx(2)];
  if (!live.length)     return ['high_card', []];   /* 全是石头：无组合 */
  var hi = 0;
  for (i = 1; i < live.length; i++)
    if (live[i].r > live[hi].r) hi = i;              /* 高牌取最大点，同点靠左 */
  return ['high_card', [livePos[hi]]];
}

/* ---------- 单牌 / 牌组条件（与 rogue_core.card_match / contains 同义） ---------- */
function rgCardMatch(c, cond, faceAll){
  if (cond == null) return true;
  if (rgIsStone(c)) return false;               /* 石头无点数无花色 */
  var r = c.r;
  if (cond === 'face')  return rgIsFace(c, faceAll);
  if (cond === 'even')  return RG_EVEN.indexOf(r) >= 0;
  if (cond === 'odd')   return RG_ODD.indexOf(r) >= 0;
  if (cond.indexOf('rank_any:') === 0)
    return rgIntList(cond.slice(9)).indexOf(r) >= 0;
  if (cond.indexOf('rank:') === 0)
    return rgIntList(cond.slice(5)).indexOf(r) >= 0;
  if (cond.indexOf('suit:') === 0)
    return rgIsWild(c) || c.s === parseInt(cond.slice(5), 10);
  if (cond.indexOf('enh:') === 0)                 /* P10a Golden Ticket */
    return (c.enh || '') === cond.slice(4);
  return false;
}
function rgIntList(s){
  var out = [], parts = s.split(','), i;
  for (i = 0; i < parts.length; i++)
    if (parts[i] !== '') out.push(parseInt(parts[i], 10));
  return out;
}
function rgContains(cards, cond, fourFingers, smeared, shortcut){
  if (cond == null) return true;
  if (cond.indexOf('cards_le:') === 0)
    return cards.length <= parseInt(cond.slice(9), 10);
  var live = [], counts = {}, i;
  for (i = 0; i < cards.length; i++) if (!rgIsStone(cards[i])) live.push(cards[i]);
  if (cond === 'four_suits'){                    /* P9 Flower Pot */
    var got = {};
    for (i = 0; i < live.length; i++){
      var suits = rgCardSuits(live[i], smeared), j;
      for (j = 0; j < suits.length; j++) got[suits[j]] = 1;
    }
    return !!(got[0] && got[1] && got[2] && got[3]);
  }
  if (cond.indexOf('suit:') === 0){              /* P10b Seeing Double */
    for (i = 0; i < live.length; i++)
      if (rgCardMatch(live[i], cond)) return true;
    return false;
  }
  for (i = 0; i < live.length; i++)
    counts[live[i].r] = (counts[live[i].r] || 0) + 1;
  var r, two = 0, mx = 0;
  for (r in counts){ if (counts[r] >= 2) two++; if (counts[r] > mx) mx = counts[r]; }
  if (cond === 'pair')     return mx >= 2;
  if (cond === 'two_pair') return two >= 2;
  if (cond === 'trips')    return mx >= 3;
  if (cond === 'quads')    return mx >= 4;
  if (cond === 'straight' || cond === 'flush' || cond === 'full_house'
      || cond === 'straight_flush'){
    var t = rgHandType(cards, fourFingers, smeared, shortcut)[0];
    return t === cond || ((cond === 'straight' || cond === 'flush')
      && t === 'straight_flush');
  }
  return false;
}
function rgStaticCondOk(st, played, cond, fourFingers, smeared, shortcut, heldCards){
  if (cond == null) return true;
  if (cond === 'discards_zero') return (st.discards || 0) === 0;
  if (cond === 'boss_blind') return Number(st.blindNo) === 2;   /* P9 Matador */
  if (cond.indexOf('held_suits:') === 0){       /* P10b Blackboard */
    var want = rgIntList(cond.slice(11)), hc = heldCards || [], i;
    for (i = 0; i < hc.length; i++){
      if (rgIsStone(hc[i]) || rgIsWild(hc[i])) continue;   /* 无花色/任意花色不计 */
      if (want.indexOf(hc[i].s) < 0) return false;
    }
    return true;
  }
  return rgContains(played, cond, fourFingers, smeared, shortcut);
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
/* reset_on:"face_scored"：本手计分含人头牌 → 清零且当手不贡献（Ride the Bus）
 * P10b：faceAll（Pareidolia）下所有非石头计分牌都算人头 → 每手都清零。 */
function rgGrowthResets(eff, played, scoring, faceAll){
  var gdef = eff.growth || [], i, hasReset = false;
  for (i = 0; i < gdef.length; i++)
    if (gdef[i].reset_on === 'face_scored') hasReset = true;
  if (!hasReset) return false;
  for (i = 0; i < scoring.length; i++)
    if (rgIsFace(played[scoring[i]], faceAll)) return true;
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
    case 'rerolls':         return st.rerolls || 0;        /* P8 Flash Card */
    case 'cards_removed':   return st.cardsRemoved || 0;   /* P9 Erosion */
    case 'packs_skipped':   return st.packsSkipped || 0;   /* P10a Red Card */
    case 'tarots_used':     return st.tarotsUsed || 0;     /* P10a Fortune Teller */
    default: return 0;
  }
}

/* P8/P9/P10 乘区成长计数（Glass Joker/Campfire/Lucky Cat/Constellation）：
 * state 里的会话累计值 */
function rgXGrowthCount(st, xg){
  if (!xg) return 0;
  if (xg.on === 'glass_broken') return Number(st.glassBroken || 0);
  if (xg.on === 'joker_sold')   return Number(st.jokersSold || 0);
  if (xg.on === 'lucky_triggers') return Number(st.luckyTriggers || 0);
  if (xg.on === 'planets_used') return Number(st.planetsUsed || 0);  /* P10b */
  return 0;
}

function rgFireOps(eff, cur){
  /* 应用一组 ops（chips/mult/xmult 精确；money 词表不进本手分，从不影响预览数值） */
  var ops = eff.ops || [], i, op, k, n;
  for (i = 0; i < ops.length; i++){
    op = ops[i]; k = op[0]; n = op[1];
    if (k === 'chips')      cur.chips += n;
    else if (k === 'mult')  cur.mult += n;
    else if (k === 'xmult') rgApplyXmul(cur, rgXmulPct(n));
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
  var jks = st.jokers || [];
  var anyFace = rgPareidolia(st), anyDbl = rgDoubleOdds(st);   /* P10b 全局开关 */
  var anyFF = false, anySM = false, anySC = false;
  for (i = 0; i < jks.length; i++){
    var eFF = effOf(jks[i]);
    if (!eFF) continue;
    if (eFF.four_fingers) anyFF = true;
    if (eFF.smeared) anySM = true;
    if (eFF.shortcut) anySC = true;
  }
  var det = rgHandType(played, anyFF, anySM, anySC);
  var htype = det[0];
  var base = RG_BASE[htype];
  var bossEff = rgBossEff(st);
  var lv = rgBossLevel(bossEff, htype,
    (st.handLevels && st.handLevels[htype]) || { chips: base[0], mult: base[1] });
  var cur = { chips: lv.chips, mult: lv.mult, bp: 10000 };
  var notes = [];
  var heldAll = [];
  for (i = 0; i < hand.length; i++) if (!(i in sel)) heldAll.push(hand[i]);

  function effOf(jk){ return (jk && jk.eff) || null; }

  /* scoring 集：组成牌型的牌 + 石头牌（打出必计分）；Splash（score_all）放开为全部 */
  var scoring = det[1].slice();
  for (i = 0; i < played.length; i++)
    if (rgIsStone(played[i]) && scoring.indexOf(i) < 0) scoring.push(i);
  scoring.sort(function(a,b){ return a - b; });
  var anySplash = false;
  for (i = 0; i < jks.length; i++){
    var e0 = effOf(jks[i]);
    if (e0 && e0.score_all){ anySplash = true; break; }
  }
  if (anySplash){ scoring = []; for (i = 0; i < played.length; i++) scoring.push(i); }
  var scoringSet = {};
  scoring.forEach(function(x){ scoringSet[x] = 1; });

  /* ===== 第 1 段：出牌牌面左→右（每张先面值，再「版本 → 增强 → 蜡封 → 小丑槽
     card_scored」；首张计分牌按 retrigger/红封次数同序复跑，chance 不重掷） ===== */
  var firstScored = -1;
  for (i = 0; i < scoring.length; i++)
    if (!rgDebuffed(st, played[scoring[i]])){ firstScored = scoring[i]; break; }
  var firstFace = -1;
  for (i = 0; i < scoring.length; i++){
    var c0 = played[scoring[i]];
    if (rgDebuffed(st, c0)) continue;          /* P8：削弱牌不算首个计分 */
    if (!rgIsStone(c0) && rgIsFace(c0, anyFace)){ firstFace = scoring[i]; break; }
  }
  var rts = [];
  for (i = 0; i < jks.length; i++){
    var eR = effOf(jks[i]);
    if (eR && eR.retrigger)
      rts.push({ slot: i, times: eR.retrigger.times || 1,
                 on: eR.retrigger.on || 'first_scored',
                 cond: eR.retrigger.cond || null });
  }
  var expectMoney = [];          /* chance 类期望进 notes，不进分 */
  var cardSum = 0;               /* 计分牌面合计（含复跑/增强/版本筹码；三段展示用） */
  var cardNotes = [];
  function fireCardEffect(ci, d, prefix){
    if (!d) return;
    var eff = d.effect || '', p = d.param || {};
    if (eff === 'chips' || eff === 'stone'){
      var n = Number(p.chips || 0);
      if (n){ cur.chips += n; cardSum += n; }
    } else if (eff === 'mult'){
      cur.mult += Number(p.mult || 0);
    } else if (eff === 'xmult' || eff === 'glass'){
      var x = Number(p.xmult || 1);
      if (x !== 1) rgApplyXmul(cur, rgXmulPct(x));
    }
  }
  function scoreOne(ci){
    var c = played[ci];
    if (rgDebuffed(st, c)) return;                 /* P8 削弱：无面值/无触发 */
    if (!rgIsStone(c)){                            /* 石头无面值，只吃增强 +50 */
      var cv = rgChipValue(c.r);
      cur.chips += cv;
      cardSum += cv;
    }
    fireCardEffect(ci, c.ed ? rgEDef(st, 'editions', c.ed) : null, 'ed');
    fireCardEffect(ci, c.enh ? rgEDef(st, 'enhancements', c.enh) : null, 'enh');
    if (c.seal){
      var sd = rgEDef(st, 'seals', c.seal);
      if (sd && sd.effect === 'seal_gold')
        cardNotes.push('金封 +$' + Number((sd.param || {}).money || 3) + '（到账）');
    }
    for (var s = 0; s < jks.length; s++){
      var ef = effOf(jks[s]);
      if (!ef || ef.trigger !== 'card_scored') continue;
      var cond = ef.cond;
      if (cond === 'face_first'){
        if (rgIsStone(c) || !rgIsFace(c, anyFace)) continue;
        if (ci !== firstFace) continue;           /* 复跑同卡仍算首个（红队定稿） */
      } else if (!rgCardMatch(c, cond, anyFace)) continue;
      rgFireOps(ef, cur);
      /* P10a Golden Ticket：money 词表不进本手分，只提示到账 */
      var opsM = ef.ops || [];
      for (var om = 0; om < opsM.length; om++){
        if (opsM[om][0] === 'money'){
          var mnote = (jks[s].name || jks[s].id || ('槽位' + (s + 1)))
            + ' +$' + opsM[om][1] + '（到账）';
          if (notes.indexOf(mnote) < 0) notes.push(mnote);
        }
      }
    }
  }
  for (i = 0; i < played.length; i++){
    if (!(i in scoringSet)) continue;
    if (rgDebuffed(st, played[i])) continue;       /* P8 削弱：不触发红封/复跑/chance */
    scoreOne(i);
    var cE = played[i];
    var red = cE.seal ? rgEDef(st, 'seals', cE.seal) : null;
    if (red && red.effect === 'seal_red'){
      var times = Number((red.param || {}).times || 1);
      for (var rr = 0; rr < times; rr++) scoreOne(i);   /* 红封复跑（确定性） */
    }
    for (var t = 0; t < rts.length; t++){
      var rt = rts[t];
      if (rt.on === 'card_match'){                 /* P10b Hack */
        if (!rgCardMatch(cE, rt.cond, anyFace)) continue;
      } else if (i !== (rt.on === 'first_scored' ? firstScored : firstFace)) continue;
      for (var x = 0; x < rt.times; x++) scoreOne(i);
    }
    /* chance on card_scored：每张计分匹配牌掷一次（money，进期望 notes） */
    for (var s2 = 0; s2 < jks.length; s2++){
      var ef2 = effOf(jks[s2]);
      if (!ef2 || !ef2.chance) continue;
      var ch = ef2.chance;
      if ((ch.on || 'card_scored') !== 'card_scored') continue;
      if (ch.cond && !rgCardMatch(played[i], ch.cond, anyFace)) continue;
      expectMoney.push({ slot: s2, name: jks[s2].name || jks[s2].id,
                         money: (ch.money || 0) * (anyDbl ? 2 : 1) / (ch.denom || 1) });
    }
  }

  /* ===== 第 2 段：小丑槽左→右（static / hand_contains / scaler / growth 现值 /
     random）——xmult 与加法 op 的先后按槽序，与冻结一致 ===== */
  for (i = 0; i < jks.length; i++){
    var jk = jks[i], ef = effOf(jk);
    if (!ef) continue;
    var nm = jk.name || jk.id || ('槽位' + (i + 1));
    /* P7-4 小丑版本：Foil/Holo/Poly 在该槽位先结算，再跑自身效果 */
    if (jk.ed){
      var edd = rgEDef(st, 'editions', jk.ed);
      if (edd){
        var ep = edd.param || {};
        if (edd.effect === 'chips') cur.chips += Number(ep.chips || 0);
        else if (edd.effect === 'mult') cur.mult += Number(ep.mult || 0);
        else if (edd.effect === 'xmult')
          rgApplyXmul(cur, rgXmulPct(ep.xmult || 1));
      }
    }
    var trig = ef.trigger;
    if (trig === 'static'){
      if (rgStaticCondOk(st, played, ef.cond, anyFF, anySM, anySC, heldAll))
        rgFireOps(ef, cur);
    } else if (trig === 'hand_contains'){
      if (rgContains(played, ef.cond, anyFF, anySM, anySC)){
        var hcOk = true;
        if (ef.held_cond != null){
          hcOk = false;
          for (var hh = 0; hh < heldAll.length; hh++)
            if (rgCardMatch(heldAll[hh], ef.held_cond, anyFace)){ hcOk = true; break; }
        }
        if (hcOk){
          rgFireOps(ef, cur);
          if (ef.make === 'tarot')            /* P10a Superposition */
            notes.push(nm + ' 顺子 + 手中 A → 造一张塔罗（需槽位）');
        }
      }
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
            else if (kk === 'xmult')
              rgApplyXmul(cur, rgXmulPct(nn));
            else if (kk === 'money')
              expectMoney.push({ slot: i, name: nm, money: nn });
          }
        }
      }
    }
    /* growth 现值（无 trigger 的纯成长卡也在此贡献） */
    var gc = rgGrowthContrib(jk, ef);
    if (gc && !rgGrowthResets(ef, played, scoring, anyFace)){
      if (gc[0] === 'chips') cur.chips += gc[1];
      else cur.mult += gc[1];
    }
    /* P8 乘区成长（Glass Joker/Campfire）：分数级倍率累积进 bp */
    if (ef.xgrowth){
      var xgN = rgXGrowthCount(st, ef.xgrowth);
      var xgPct = 100 + Number(ef.xgrowth.bp || 0) * xgN;
      if (xgPct > 100) rgApplyXmul(cur, xgPct);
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

  /* ===== 第 3 段：手牌持有类（先钢铁牌逐张 ×1.5，再 held_card /
     held_lowest_mult 小丑槽左→右） ===== */
  var heldIdx = [];
  for (i = 0; i < hand.length; i++) if (!(i in sel)) heldIdx.push(i);
  /* P8：削弱牌在 held 段完全不触发；Mime 让每个 held 触发额外执行 n 次 */
  var heldLive = heldIdx.filter(function(x){ return !rgDebuffed(st, hand[x]); });
  var heldExtra = 0;
  for (i = 0; i < jks.length; i++){
    var eRH = effOf(jks[i]);
    if (eRH && eRH.retrigger_held) heldExtra += Number(eRH.retrigger_held || 0);
  }
  var heldTimes = 1 + heldExtra;
  for (i = 0; i < heldLive.length; i++){
    var hc = hand[heldLive[i]];
    if (hc.enh === 'steel'){
      var stl = rgEDef(st, 'enhancements', 'steel');
      var sx = Number(((stl && stl.param) || {}).xmult || 1.5);
      if (sx !== 1){
        rgApplyXmul(cur, rgXmulPct(sx));        /* 钢铁持有 ×1.5 */
        for (var hs = 1; hs < heldTimes; hs++)
          rgApplyXmul(cur, rgXmulPct(sx));      /* P8 Mime 重触发 */
      }
    }
  }
  for (i = 0; i < jks.length; i++){
    var jk2 = jks[i], ef2 = effOf(jk2);
    if (!ef2) continue;
    if (ef2.trigger === 'held_card'){
      for (var h = 0; h < heldLive.length; h++){
        if (rgCardMatch(hand[heldLive[h]], ef2.cond, anyFace)){
          rgFireOps(ef2, cur);
          for (var ht = 1; ht < heldTimes; ht++) rgFireOps(ef2, cur);
        }
      }
    }
    if (ef2.held_lowest_mult != null && heldLive.length){
      var mi = heldLive[0];
      for (h = 1; h < heldLive.length; h++)
        if (hand[heldLive[h]].r < hand[mi].r) mi = heldLive[h];  /* 同点取最左 */
      for (h = 0; h < heldTimes; h++)
        cur.mult += ef2.held_lowest_mult * hand[mi].r;            /* A=14→+28 */
    }
  }

  /* ===== 近似 / 到账备注（notes）===== */
  /* P7-4 增强/蜡封：概率与关底类只进 notes，不进本手分（确定性部分已在上面的
     scoreOne/钢铁持有段精确计入）。 */
  for (i = 0; i < cardNotes.length; i++)
    if (notes.indexOf(cardNotes[i]) < 0) notes.push(cardNotes[i]);
  for (i = 0; i < played.length; i++){
    var pc0 = played[i];
    if (pc0.enh === 'lucky')
      notes.push('幸运 1/5 +20 倍率、1/15 +$20（概率 ~）');
    else if (pc0.enh === 'glass')
      notes.push('玻璃 计分后 1/4 破碎（概率 ~）');
    else if (pc0.enh === 'gold')
      notes.push('黄金 关底仍在手 +$3（关底）');
    if (pc0.seal === 'purple')
      notes.push('紫封 弃掉时生成一张塔罗（需槽位）');
  }
  for (i = 0; i < heldIdx.length; i++){
    var hc2 = hand[heldIdx[i]];
    if (rgDebuffed(st, hc2)) continue;          /* P8：削弱牌关底不触发 */
    if (hc2.enh === 'gold')
      notes.push('黄金 关底仍在手 +$' + (3 * heldTimes) + '（关底'
        + (heldTimes > 1 ? '，含 Mime 重触发' : '') + '）');
    if (hc2.seal === 'blue')
      notes.push('蓝封 关底生成「' + (RG_TYPE_CN[htype] || htype) + '」星球卡'
        + (heldTimes > 1 ? ' ×' + heldTimes : '') + '（需槽位）');
    if (hc2.seal === 'purple')
      notes.push('紫封 弃掉时生成一张塔罗（需槽位）');
  }
  /* chance 类期望（不进分）：card_scored 每手期望 + held 关底期望 */
  for (i = 0; i < jks.length; i++){
    var jk3 = jks[i], ef3 = effOf(jk3);
    if (!ef3 || !ef3.chance) continue;
    var ch3 = ef3.chance, nm3 = jk3.name || jk3.id || ('槽位' + (i + 1));
    if (ch3.make === 'tarot')             /* P10a 8 Ball */
      notes.push(nm3 + ' ' + rgOddsTxt(ch3.denom, anyDbl)
        + ' 概率造一张塔罗（需槽位）');
    if ((ch3.on || 'card_scored') === 'card_scored'){
      var m = 0;
      for (var q = 0; q < expectMoney.length; q++)
        if (expectMoney[q].slot === i) m += expectMoney[q].money;
      if (m) notes.push(nm3 + ' 期望 +$' + rgRound1(m) + '（期望 ~）');
    } else if (ch3.on === 'held'){
      var hits = 0;
      for (var h2 = 0; h2 < hand.length; h2++)
        if (!rgDebuffed(st, hand[h2])
            && (!ch3.cond || rgCardMatch(hand[h2], ch3.cond, anyFace))) hits++;
      var em = hits * (ch3.money || 0) * (anyDbl ? 2 : 1) / (ch3.denom || 1);
      if (em) notes.push(nm3 + ' 关底期望 +$' + rgRound1(em) + '（期望 ~）');
    }
  }
  /* P10b：Space Joker 升级 / Pareidolia 全局人头 / Oops 概率翻倍提示 */
  for (i = 0; i < jks.length; i++){
    var efH = effOf(jks[i]);
    if (!efH) continue;
    var nmH = jks[i].name || jks[i].id || ('槽位' + (i + 1));
    if (efH.hand_upgrade_chance)
      notes.push(nmH + ' ' + rgOddsTxt(efH.hand_upgrade_chance.denom, anyDbl)
        + ' 概率把「' + (RG_TYPE_CN[htype] || htype) + '」升 1 级（出牌后到账）');
    if (efH.pareidolia)
      notes.push(nmH + ' 所有牌视为人头牌（本手人头判定已按此计）');
    if (efH.double_odds)
      notes.push(nmH + ' 所有概率翻倍（本手概率已按 ×2 计）');
  }
  /* P10a 开包/选盲注造卡类（不进本手分，只提示） */
  for (i = 0; i < jks.length; i++){
    var efT = effOf(jks[i]);
    if (!efT) continue;
    var nmT = jks[i].name || jks[i].id || ('槽位' + (i + 1));
    if (efT.pack_chance && efT.pack_chance.make === 'tarot')
      notes.push(nmT + ' 开补充包 1/' + (efT.pack_chance.denom || 1)
        + ' 概率造一张塔罗（需槽位）');
    if (efT.blind_start){
      var bt = efT.blind_start;
      if (bt.tarot) notes.push(nmT + ' 选盲注时造 ' + bt.tarot + ' 张塔罗（需槽位）');
      if (bt.jokers) notes.push(nmT + ' 选盲注时造 ' + bt.jokers + ' 张 '
        + (bt.rarity === 'common' ? 'Common' : bt.rarity) + ' 小丑（需槽位）');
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
    else if (t4.kind === 'rank' && tgtRank != null){
      /* 2026-11-15：目标点数按牌面写法显示（11-14 → J/Q/K/A），别露 14 这种内部值 */
      var rt4 = tgtRank === 14 ? 'A' : tgtRank === 13 ? 'K' : tgtRank === 12 ? 'Q'
        : tgtRank === 11 ? 'J' : String(tgtRank);
      notes.push(nm4 + ' 本关目标点数 ' + rt4 + '（弃牌命中才到账，不计本手）');
    }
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
   * cardChips = chips − base；注意小丑 chips 加成也落在 cardChips 里（口径就是差值）。
   * P8：分数级乘区累积在 bp（初始 10000），最终分一次取整：
   * score = chips × mult × bp // 10000（与服务端 score_play 同义）。 */
  var bp = Math.round(cur.bp == null ? 10000 : cur.bp);
  var score = Math.floor(Math.round(cur.chips) * Math.round(cur.mult) * bp / 10000);
  return { handType: htype,
           level: { chips: lv.chips, mult: lv.mult },
           base: Math.round(lv.chips),
           cardChips: Math.round(cur.chips) - Math.round(lv.chips),
           cardOnly: Math.round(cardSum),
           jokerChips: Math.round(cur.chips) - Math.round(lv.chips) - Math.round(cardSum),
           chips: Math.round(cur.chips), mult: Math.round(cur.mult),
           bp: bp, score: score, notes: notes };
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
  var anyFF = (st.jokers || []).some(function(j){
    return !!(j && j.eff && j.eff.four_fingers);
  });
  var anySM = (st.jokers || []).some(function(j){
    return !!(j && j.eff && j.eff.smeared);
  });
  var anySC = (st.jokers || []).some(function(j){
    return !!(j && j.eff && j.eff.shortcut);
  });
  var det = rgHandType(played, anyFF, anySM, anySC), htype = det[0];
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
    if (rgDebuffed(st, played[i])) continue;    /* P8 削弱牌无面值 */
    if (splash || (i in scoring) || rgIsStone(played[i])){
      if (!rgIsStone(played[i])) chips += rgChipValue(played[i].r);
      var sdef = played[i].enh
        ? rgEDef(st, 'enhancements', played[i].enh) : null;   /* P7-4 增强筹码 */
      if (sdef && (sdef.effect === 'chips' || sdef.effect === 'stone'))
        chips += Number((sdef.param || {}).chips || 0);
    }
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

/* 12 牌型键序（面板降序展示用：大到小；含 3 个秘密牌型） */
export function rgTypeOrder(){ return ['flush_five','flush_house','five_of_a_kind',
  'straight_flush','quads','full_house','flush','straight','trips','two_pair',
  'pair','high_card']; }

/* 商店专属控件（小丑「卖」按钮等）的显示条件（P7-3 用户实报：
   Boss 关达标瞬间 RG.st 已是 phase='shop'，但画面还冻结在盲注帧，卖按钮漏出）。
   只有「当前显示的就是商店画面」才允许：phase=shop 且不在出牌/击破动画
   （anim/played）、不在提现屏（cashing）。纯函数，node 可测。 */
export function rgShopChrome(st, anim, played, cashing){
  return !!(st && st.phase === 'shop' && !anim && !played && !cashing);
}
