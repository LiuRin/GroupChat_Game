/* tools/preview_conformance.js — G7 质量门：js/rogue_preview.js ↔ rogue_core 黄金向量对拍
 * （P6-1，ROGUE-PLAN §2 质量门表 G7 行；期望值由 tools/gen_vectors.py 用
 *   gq.games.rogue_core.score_play 预先生成于 tools/preview_vectors.json）
 *
 * 用法：node tools/preview_conformance.js    全对拍通过 exit 0；任何不一致 exit 1 并打印差异。
 *
 * 实现：以 data/rogue_jokers.json 的结构化条目作 eff，按向量拼 rgPreview 的 state
 * 片段，逐条对拍 handType/chips/mult/bp/score（含升级 level 向量）。本文件本体走
 * CommonJS（require + 动态 import），js/rogue_preview.js 是 ESM——由 node 的
 * module 语法检测按文件区分，保证「node 直接 import 预览模块」这一 G7 前提。
 */
'use strict';
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');

function loadJson(rel) {
  return JSON.parse(fs.readFileSync(path.join(ROOT, rel), 'utf8'));
}

async function main() {
  const mod = await import(
    'file:///' + path.join(ROOT, 'js', 'rogue_preview.js').replace(/\\/g, '/')
      + '?v=' + Date.now());
  const rgPreview = mod.rgPreview;
  if (typeof rgPreview !== 'function')
    throw new Error('js/rogue_preview.js 未导出 rgPreview');

  const jdata = loadJson('data/rogue_jokers.json');
  const CFG = {};
  for (const j of jdata.jokers) CFG[j.id] = j;
  /* P7-4：增强/版本/蜡封定义按服务端 state.edefs 形状喂给预览 */
  const edata = loadJson('data/rogue_enhancements.json');
  const EDEFS = { enhancements: {}, editions: {}, seals: {} };
  for (const kind of ['enhancements', 'editions', 'seals'])
    for (const d of (edata[kind] || [])) EDEFS[kind][d.id] = d;
  const vecs = loadJson('tools/preview_vectors.json').vectors;

  let pass = 0;
  let jokerChipVec = 0;
  const fails = [];
  for (const v of vecs) {
    const st = {
      hand: v.hand,
      jokers: (v.jokers || []).map(function (j) {
        const def = CFG[j.id] || {};
        const out = { id: j.id, g: j.g || [], eff: def, name: def.name, sticker: def.sticker };
        if (j.ed) out.ed = j.ed;        /* P7-4 小丑版本 */
        return out;
      }),
      edefs: EDEFS,                     /* P7-4 增强/版本/蜡封定义 */
      handLevels: v.handLevels,
      hands: v.hands,
      discards: v.discards,
      money: v.money,
      deckLeft: v.deckLeft,
      handTypeCounts: v.handTypeCounts || {},
      curTarget: v.curTarget,
      /* P8：会话累计计数（Flash Card / Glass Joker / Campfire 成长） */
      rerolls: v.rerolls || 0,
      glassBroken: v.glassBroken || 0,
      jokersSold: v.jokersSold || 0,
      /* P9：Matador / Erosion / Lucky Cat 状态（预览同口径） */
      blindNo: v.blindNo || 0,
      cardsRemoved: v.cardsRemoved || 0,
      luckyTriggers: v.luckyTriggers || 0,
      /* P10a：Red Card / Fortune Teller 状态（预览同口径） */
      packsSkipped: v.packsSkipped || 0,
      tarotsUsed: v.tarotsUsed || 0,
      /* P10b：Constellation 状态（预览同口径） */
      planetsUsed: v.planetsUsed || 0,
      /* P7-2：Boss 词条与本关已打牌型（预览吃词条修正 + 入口拒绝判定） */
      boss: v.boss || null,
      blindTypes: v.blindTypes || []
    };
    const diff = [];
    if (v.want && v.want.blocked != null) {
      /* P7-2 block 向量：不算分，对拍 rgBossBlocked（The Eye/Mouth/Psychic） */
      if (typeof mod.rgBossBlocked !== 'function') {
        diff.push('rogue_preview.js 未导出 rgBossBlocked');
      } else {
        let blk = null, err = null;
        try { blk = mod.rgBossBlocked(st, v.sel); }
        catch (e) { err = e && e.message; }
        if (err) diff.push('rgBossBlocked 抛错: ' + err);
        else if (v.want.blocked && !blk) diff.push('应被词条拒绝但未拒绝');
        else if (!v.want.blocked && blk) diff.push('不应拒绝却报: ' + blk);
      }
      if (!diff.length) pass++;
      else fails.push({ name: v.name, sel: v.sel, diff: diff });
      continue;
    }
    let out = null;
    let err = null;
    try { out = rgPreview(st, v.sel); }
    catch (e) { err = e && e.message; }
    const w = v.want;
    if (err) diff.push('抛错: ' + err);
    else if (!out) diff.push('rgPreview 返回空');
    else {
      if (out.handType !== w.handType)
        diff.push('handType: 出 ' + out.handType + ' / 期望 ' + w.handType);
      if (out.chips !== w.chips)
        diff.push('chips: 出 ' + out.chips + ' / 期望 ' + w.chips);
      if (out.mult !== w.mult)
        diff.push('mult: 出 ' + out.mult + ' / 期望 ' + w.mult);
      /* P8：分数级乘区基点 bp（缺省 10000）+ 一次取整后的 score 一起照拍 */
      if (w.bp != null && out.bp !== w.bp)
        diff.push('bp: 出 ' + out.bp + ' / 期望 ' + w.bp);
      if (out.score !== w.score)
        diff.push('score: 出 ' + out.score + ' / 期望 ' + w.score);
      /* T1 分解式（2026-11-14）：base/cardChips 与 chips/mult/score 一起照拍 */
      if (out.base !== w.base)
        diff.push('base: 出 ' + out.base + ' / 期望 ' + w.base);
      if (out.cardChips !== w.cardChips)
        diff.push('cardChips: 出 ' + out.cardChips + ' / 期望 ' + w.cardChips);
      /* P7-3 三段分解不变式：base + cardOnly + jokerChips = chips（预览含
         确定性小丑筹码；UI 的蓝计三段按此显示） */
      if (out.cardOnly != null && out.jokerChips != null){
        if (out.base + out.cardOnly + out.jokerChips !== out.chips)
          diff.push('三段分解: ' + out.base + '+' + out.cardOnly + '+'
            + out.jokerChips + ' != ' + out.chips);
        if (out.jokerChips) jokerChipVec++;
      }
      if (w.level && (!out.level || out.level.chips !== w.level.chips
        || out.level.mult !== w.level.mult))
        diff.push('level: 出 ' + JSON.stringify(out.level)
          + ' / 期望 ' + JSON.stringify(w.level));
    }
    if (diff.length) fails.push({ name: v.name, sel: v.sel, diff: diff });
    else pass++;
  }

  /* P7-3 商店专属控件状态机（用户实报：击破动画期间不能露出「卖」按钮）：
     纯函数 rgShopChrome 只在这 5 种状态下判断，node 直接断言。 */
  let uiPass = 0;
  const uiCases = [
    ['商店画面显示商店控件', { phase: 'shop' }, false, null, false, true],
    ['盲注画面不显示', { phase: 'blind' }, false, null, false, false],
    ['击破动画（anim）不显示', { phase: 'shop' }, true, [{ r: 7, s: 0 }], false, false],
    ['冻结帧（played）不显示', { phase: 'shop' }, false, [{ r: 7, s: 0 }], false, false],
    ['提现屏（cashing）不显示', { phase: 'shop' }, false, null, true, false]
  ];
  for (const c of uiCases) {
    const got = mod.rgShopChrome
      ? !!mod.rgShopChrome(c[1], c[2], c[3], c[4])
      : false;
    if (got === c[5]) uiPass++;
    else fails.push({ name: 'UI·' + c[0], sel: [], diff: ['rgShopChrome 出 ' + got + ' / 期望 ' + c[5]] });
  }
  console.log('G7 商店控件状态机: ' + uiPass + '/' + uiCases.length + ' 通过');
  console.log('G7 预览小丑筹码三段分解: ' + jokerChipVec + ' 条向量 jokerChips>0');

  for (const f of fails) {
    console.log('FAIL  ' + f.name + '  sel=' + JSON.stringify(f.sel));
    for (const d of f.diff) console.log('      ' + d);
  }
  console.log('G7 preview 对拍: ' + pass + '/' + vecs.length + ' 通过'
    + (fails.length ? '，' + fails.length + ' 条不一致' : '，全绿'));
  if (fails.length) process.exit(1);
}

main().catch(function (e) { console.error('对拍器异常: ' + e.message); process.exit(1); });
