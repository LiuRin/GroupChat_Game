/* 全站游戏封面（2026-11-07 视觉 v3）
 * 纯展示层：只往 view-head 后面插一块 .cv，不碰任何游戏逻辑、不新增接口、不新增资源。
 * - 每个视图借一个色相（--cvh）+ 一个纯 SVG 玩法图形做辨识度，色相沿用首页光谱的取值域
 * - 右侧两行真实数据来自只读的 /api/pass/profile（取不到就显示 —，不阻塞渲染）
 * - CTA 只做「滚动 + 聚焦」，不替用户按开始，避免与各种开局状态机耦合
 * - 2026-11-07 晚：斗地主 / 琼琼麻将两张牌桌也纳入（用户要求全站封面款式统一）；
 *   色相不再走光谱公式，与首页两张卡的 accent 对齐（--red≈2°、--mint≈165°）
 * - 2026-11-09：补齐后到的两个功能页 lianli / stocks（16 / 17），沿用「色相对齐首页卡」的口径
 */
(function () {
  /* 封面配置表，字段契约：
   * v=视图 id（对应 `#view-<v>`，须与 store.js 的 VIEWS 一致）；no/en/name=编号与标题；
   * hue=色相角（度，写进 CSS 变量 --cvh）；art=ART 里的图形键；
   * tier=档案接口 tiers 的键（该玩法没有段位时为 null）；stat=[档案 st 的字段名, 单位]；
   * note=没有真实成绩时第二行显示的话；lb=该玩法有没有榜单（决定第二个 CTA 滚到哪）。 */
  var C = [
    { v:'quiz', en:'QUIZ', name:'群内小测', hue:38, art:'cards',
      lede:'换一张不点名的特征卡。群里谁是什么类型，测完自己知道。',
      tags:['不点真名','特征卡'], tier:null, note:'测完抽一张', lb:false },
    { v:'reaction', en:'REFLEX', name:'反应速度', hue:158, art:'pulse',
      lede:'连测五轮取平均，抢跑要重来。等面板整个亮起来，再点下去。',
      tags:['5 轮平均','生涯最快','自己命名'], tier:'rx', stat:['rx_best',' ms'], lb:true },
    { v:'gacha', en:'GACHA', name:'表情包抽卡', hue:330, art:'star',
      lede:'群里常用的那些图，抽到哪张，就说明你此刻该发它。图鉴跟着通行证存。',
      tags:['SSR 5%','十连保底','可当头像'], tier:null, note:'看手气', lb:true },
    { v:'board', en:'BOARD', name:'留言板', hue:278, art:'bubble',
      lede:'想说什么就写。认领了角色，留言会自动归到「角色认领」里对应的类型下面。',
      tags:['可评论','可贴表情','角色认领'], tier:null, note:'随便聊聊', lb:false },
    { v:'gomoku', en:'GOMOKU', name:'线上五子棋', hue:230, art:'board',
      lede:'建个房甩个号给群友，进房就能下。赢了记分，输了也有分。',
      tags:['双人联机','15×15','赢 15 分'], tier:'gomoku', note:'甩个房号', lb:true },
    { v:'spy', en:'SPY', name:'谁是卧底', hue:14, art:'eye',
      lede:'三到八人，各说各的，投出那个拿到另一个词的人。',
      tags:['3–8 人','描述投票','找出卧底'], tier:'spy', note:'约人开局', lb:true },
    { v:'draw', en:'DRAW', name:'你画我猜', hue:62, art:'wave',
      lede:'一个人画，整桌弹幕抢答。手速和脑洞都得在线。',
      tags:['一人画','弹幕抢答','甩表情'], tier:'draw', note:'约人开局', lb:true },
    { v:'duel', en:'DUEL', name:'手速对决', hue:86, art:'duel',
      lede:'约一位群友，屏幕变绿那一瞬间见真章，抢跑算输。',
      tags:['1v1','变绿就点','别抢跑'], tier:'duel', stat:['duel_best',' ms'], lb:true },
    { v:'chimp', en:'CHIMP', name:'数字翻牌记忆', hue:254, art:'grid',
      lede:'数字一闪就没，按 1 到 N 的顺序点回来。点错扣命。',
      tags:['顺序记忆','三条命','逐级加难'], tier:'chimp', stat:['chimp_best',' 关'], lb:true },
    { v:'num', en:'NUMBER', name:'验证码记忆', hue:206, art:'digits',
      lede:'像背短信验证码一样，看一眼，然后原样敲回去。',
      tags:['看一眼就背','位数递增','三条命'], tier:'num', stat:['num_best',' 位'], lb:true },
    { v:'seq', en:'SEQUENCE', name:'顺序记忆', hue:302, art:'lights',
      lede:'灯怎么闪，你就怎么按。每一轮都比上一轮多一下。',
      tags:['灯阵','逐轮加长','三条命'], tier:'seq', stat:['seq_best',' 关'], lb:true },
    { v:'mines', en:'MINES', name:'扫雷', hue:134, art:'mine',
      lede:'经典雷区，标旗、翻格、拼一个最快通关。手机长按插旗。',
      tags:['三档难度','长按插旗','最快通关'], tier:'mines', stat:['mines_best_exp',' s'], lb:true },
    { v:'hb', en:'HONGBAO', name:'官方红包', hue:0, art:'packet',
      lede:'人多的时候随机开抢，按在线人数拆份，先到先得。',
      tags:['随机开抢','拼手气','到点关站'], tier:null, note:'看群里人多不多', lb:false },
    { v:'ddz', en:'DDZ', name:'斗地主', hue:2, art:'poker',
      lede:'叫分抢地主，炸弹王炸翻倍，春天再翻一倍。掉线的座位有人代打，回来接着打。',
      tags:['3 人局','叫分抢地主','春天翻倍'], tier:'ddz', note:'每天前 10 局记分', lb:true },
    { v:'mj', en:'MAHJONG', name:'琼琼麻将', hue:165, art:'tile',
      lede:'四人半庄，立直、赤宝、里宝全都有。役种和点数交给引擎算，你只管摸牌。',
      tags:['4 人半庄','立直赤宝','25000 起'], tier:'mj', note:'每天前 6 场记分', lb:true },
    { v:'lianli', en:'LIANLI', name:'连连看', hue:203, art:'link',
      lede:'限时连线，点两块相同图案，最多两个拐点就能消掉。死局自动洗牌，没满员也能中途加入。',
      tags:['1~4 人','180 秒','每对 +10 分'], tier:null, note:'死局自动洗牌', lb:false },
    { v:'liar', en:'LIAR’S BAR', name:'骗子酒馆', hue:38, art:'poker',
      lede:'扣下几张牌，讲一句真话或者谎话。其他存活玩家都能喊「你骗人」。',
      tags:['2～4 人','扣牌质疑','六膛一发'], tier:null, note:'最后活着的人赢', lb:false },
    { v:'stocks', en:'STOCKS', name:'积分股市', hue:248, art:'chart',
      lede:'每只股=一个游戏，股价跟着真实游玩热度走。组织牌局=内幕消息，做空也能赚，撞上负面波动就是暴跌。',
      tags:['积分直连','每小时收盘','热度即基本面'], tier:null, note:'盈利走全站收益曲线', lb:false }
  ];

  /* 2026-11-15 二次拍板（用户改判，DESIGN §5.2 同步更正）：
     封面上**允许**一条「明确标注为导航」的 CTA，但只出现在「首次完整封面」（桌面）；
     回访紧凑条与 .cv-open 展开态都不出现（CSS 已隐藏 .cv-cta / .cv-full）。
     严禁两件事：① 假装「开始游戏」让它看起来已经执行；② 代点真实开局按钮。
     行为沿用 v3.1：scrollIntoView + focus + 短暂高亮，绝不 .click()（抽卡扣分、开房建桌
     都必须用户自己按）。文案统一用「去…区 ↓ / 往下玩 ↓」的导航语气。 */
  /* CTA 目标表：sel 是逗号分隔的候选选择器，按顺序取第一个「可见」的；
   * text 必须是导航语气（去…区 ↓），没配的视图回落 `.panel` +「往下玩 ↓」。 */
  var GO = {
    quiz:     { sel: '#quizStart', text: '去答题区 ↓' },
    reaction: { sel: '#rPanel', text: '去测试区 ↓' },
    gacha:    { sel: '#draw1', text: '去抽卡区 ↓' },
    board:    { sel: '#composerText', text: '去留言区 ↓' },
    gomoku:   { sel: '#gCreate, #gName', text: '去开房区 ↓' },
    spy:      { sel: '#spyCreate, #spyName, [data-sact="start"]', text: '去开房区 ↓' },
    draw:     { sel: '#drawCreate, #drawName, [data-dract="start"]', text: '去开房区 ↓' },
    duel:     { sel: '#duelCreate, #duelName, #dulPanel', text: '去对局区 ↓' },
    chimp:    { sel: '#chimpGo', text: '去开局区 ↓' },
    num:      { sel: '#numGo0', text: '去开局区 ↓' },
    seq:      { sel: '#seqGo0', text: '去开局区 ↓' },
    mines:    { sel: '#mnDiff, #mnAgain', text: '去开局区 ↓' },
    hb:       { sel: '#hbGo, #hbPanel', text: '去看红包区 ↓' },
    ddz:      { sel: '#ddzCreate, #ddzName, #ddzPanel', text: '去开桌区 ↓' },
    liar:     { sel: '#liarCreate, #liarName, #liarPanel', text: '去开桌区 ↓' },
    mj:       { sel: '#mjCreate, #mjName, #mjPanel', text: '去开桌区 ↓' },
    lianli:   { sel: '#lianliCreate, #lianliName, #lianliPanel', text: '去开房区 ↓' },
    stocks:   { sel: '#skQty, [data-skact="buy"], #stocksPanel', text: '去看行情区 ↓' }
  };

  /* ---------- 首次 / 回访状态 ----------
   * `gq-cv-seen` = {"mj":1,...}：进过哪个视图就记一笔，下次再进收成紧凑条。
   * 手机（≤760px）默认直接紧凑，不看这个标记——竖屏首屏寸土寸金（DESIGN §5.2）。
   * 存储失败（隐私模式 / 配额满）按「首次」安全降级：桌面看完整封面、手机仍紧凑，
   * 不抛错、不阻塞渲染。 */
  var SEEN_KEY = 'gq-cv-seen';
  function seenLoad() {
    try { return JSON.parse(localStorage.getItem(SEEN_KEY) || '{}') || {}; }
    catch (e) { return {}; }
  }
  function seenSave(o) { try { localStorage.setItem(SEEN_KEY, JSON.stringify(o)); } catch (e) {} }
  function isPhone() {
    try { return window.matchMedia('(max-width:760px)').matches; } catch (e) { return false; }
  }
  function coverOf(v) { return document.querySelector('.cv[data-v="' + v + '"]'); }
  function byView(v) {
    for (var i = 0; i < C.length; i++) if (C[i].v === v) return C[i];
    return null;
  }
  /* 两态只切 class、不重渲染：DOM 与事件监听都保留，切换零成本、不丢焦点。 */
  function setMini(box, on) {
    box.classList.toggle('cv-mini', on);
    if (!on) box.classList.remove('cv-open');
    var t = box.querySelector('.cv-mini-toggle');
    if (t) { t.textContent = '玩法说明'; t.setAttribute('aria-expanded', 'false'); }
  }

  /* 玩法图形：全部内联 SVG，零图片请求。stroke 用 currentColor，色相由 .cv-art 给。 */
  function svg(inner) {
    return '<svg viewBox="0 0 200 190" fill="none" stroke="currentColor" stroke-width="2" '
      + 'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + inner + '</svg>';
  }
  function rects(xs, ys, w, h, r, op) {
    var s = '';
    xs.forEach(function (x) { ys.forEach(function (y) {
      s += '<rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '" rx="' + r
        + '" fill="currentColor" fill-opacity="' + op + '"/>';
    }); });
    return s;
  }
  var ART = {
    cards: function () { return svg(
      '<rect x="28" y="34" width="96" height="128" rx="10" transform="rotate(-13 76 98)" opacity=".45"/>'
      + '<rect x="52" y="28" width="96" height="128" rx="10" transform="rotate(8 100 92)" opacity=".7"/>'
      + '<rect x="76" y="26" width="96" height="128" rx="10" fill="currentColor" fill-opacity=".09"/>'
      + '<path d="M92 60h64M92 76h48M92 92h58"/><circle cx="124" cy="126" r="13" fill="currentColor" fill-opacity=".35" stroke="none"/>'); },
    pulse: function () { return svg(
      '<circle cx="100" cy="96" r="20" fill="currentColor" fill-opacity=".55" stroke="none"/>'
      + '<circle cx="100" cy="96" r="42" opacity=".75"/><circle cx="100" cy="96" r="66" opacity=".4"/>'
      + '<circle cx="100" cy="96" r="88" opacity=".2"/>'
      + '<path d="M100 6v18M100 168v18M10 96h18M172 96h18"/>'); },
    star: function () { return svg(
      '<rect x="34" y="24" width="112" height="146" rx="12" fill="currentColor" fill-opacity=".07"/>'
      + '<path d="M90 50l11 24 26 3-19 18 5 26-23-13-23 13 5-26-19-18 26-3z" fill="currentColor" fill-opacity=".5" stroke="none"/>'
      + '<path d="M58 140h64M72 154h40"/>'
      + '<circle cx="158" cy="42" r="5" fill="currentColor" stroke="none" opacity=".7"/>'
      + '<circle cx="172" cy="118" r="3" fill="currentColor" stroke="none" opacity=".5"/>'); },
    bubble: function () { return svg(
      '<path d="M24 40h112a12 12 0 0112 12v52a12 12 0 01-12 12H70l-26 22v-22H24a12 12 0 01-12-12V52a12 12 0 0112-12z" fill="currentColor" fill-opacity=".08"/>'
      + '<path d="M34 64h84M34 82h62"/>'
      + '<path d="M94 116h72a12 12 0 0112 12v32a12 12 0 01-12 12h-8v18l-20-18h-44a12 12 0 01-12-12v-32a12 12 0 0112-12z" opacity=".55"/>'); },
    board: function () { return svg(
      '<path d="M28 28h144v144H28zM28 64h144M28 100h144M28 136h144M64 28v144M100 28v144M136 28v144" opacity=".35"/>'
      + '<circle cx="100" cy="100" r="13" fill="currentColor" fill-opacity=".75" stroke="none"/>'
      + '<circle cx="136" cy="64" r="13" opacity=".85"/>'
      + '<circle cx="64" cy="136" r="13" opacity=".85"/>'); },
    eye: function () { return svg(
      '<path d="M14 96s32-46 86-46 86 46 86 46-32 46-86 46-86-46-86-46z" fill="currentColor" fill-opacity=".06"/>'
      + '<circle cx="100" cy="96" r="27" fill="currentColor" fill-opacity=".3" stroke="none"/>'
      + '<circle cx="100" cy="96" r="12" fill="currentColor" stroke="none"/>'
      + '<path d="M100 42V26M100 166v-16" opacity=".5"/>'); },
    wave: function () { return svg(
      '<path d="M16 62c22-30 44 30 66 0s44-30 66 0 30 14 36 6" opacity=".8"/>'
      + '<path d="M16 100c22-30 44 30 66 0s44-30 66 0 30 14 36 6" opacity=".55"/>'
      + '<path d="M16 138c22-30 44 30 66 0s44-30 66 0 30 14 36 6" opacity=".3"/>'
      + '<circle cx="164" cy="40" r="10" fill="currentColor" fill-opacity=".4" stroke="none"/>'); },
    duel: function () { return svg(
      '<path d="M18 96h58m-18-18l18 18-18 18" opacity=".85"/>'
      + '<path d="M182 96h-58m18-18l-18 18 18 18" opacity=".85"/>'
      + '<path d="M100 24v144" stroke-dasharray="8 9" opacity=".5"/>'
      + '<circle cx="100" cy="96" r="9" fill="currentColor" fill-opacity=".5" stroke="none"/>'); },
    grid: function () { return svg(
      rects([22, 62, 102, 142], [22, 62, 102, 142], 32, 32, 6, '.10')
      + '<rect x="62" y="62" width="32" height="32" rx="6" fill="currentColor" fill-opacity=".55"/>'
      + '<path d="M28 38h20M108 118h20M148 158h12" opacity=".6"/>'); },
    digits: function () { var s = '';
      [24, 66, 108, 150].forEach(function (x, i) {
        s += '<rect x="' + x + '" y="56" width="34" height="56" rx="6" fill="currentColor" fill-opacity="'
          + (i === 1 ? '.42' : '.10') + '"/>';
      });
      return svg(s + '<path d="M24 132h160M24 146h96" opacity=".45"/>'); },
    lights: function () { return svg(
      '<circle cx="62" cy="62" r="28" fill="currentColor" fill-opacity=".12"/>'
      + '<circle cx="138" cy="62" r="28" fill="currentColor" fill-opacity=".55"/>'
      + '<circle cx="62" cy="132" r="28" fill="currentColor" fill-opacity=".35"/>'
      + '<circle cx="138" cy="132" r="28" fill="currentColor" fill-opacity=".12"/>'
      + '<path d="M62 18v14M138 18v14M62 162v14M138 162v14" opacity=".4"/>'); },
    mine: function () { return svg(
      rects([22, 62, 102, 142], [22, 62, 102, 142], 32, 32, 4, '.08')
      + '<circle cx="78" cy="78" r="11" fill="currentColor" fill-opacity=".65" stroke="none"/>'
      + '<path d="M70 70l16 16M86 70L70 86" stroke-width="3"/>'
      + '<path d="M118 118l16 16M134 118l-16 16" opacity=".7"/>'
      + '<path d="M118 46h12M124 40v12" opacity=".7"/>'); },
    packet: function () { return svg(
      '<rect x="42" y="20" width="116" height="152" rx="12" fill="currentColor" fill-opacity=".08"/>'
      + '<path d="M42 66c30 26 86 26 116 0" opacity=".6"/>'
      + '<circle cx="100" cy="102" r="24" fill="currentColor" fill-opacity=".45" stroke="none"/>'
      + '<path d="M100 88v28M90 96h20" stroke-width="2" opacity=".8"/>'
      + '<path d="M66 144h68" opacity=".4"/>'); },
    poker: function () { return svg(
      '<rect x="26" y="46" width="86" height="118" rx="10" transform="rotate(-14 69 105)" opacity=".4"/>'
      + '<rect x="54" y="40" width="86" height="118" rx="10" transform="rotate(3 97 99)" opacity=".65"/>'
      + '<rect x="84" y="36" width="86" height="118" rx="10" fill="currentColor" fill-opacity=".09"/>'
      + '<path d="M127 64c-9 11-16 16-16 24a8 8 0 0013 6l-2 8h10l-2-8a8 8 0 0013-6c0-8-7-13-16-24z" fill="currentColor" fill-opacity=".45" stroke="none"/>'
      + '<path d="M104 128h48M112 140h32" opacity=".6"/>'
      + '<path d="M70 20l10 9 9-12 9 12 10-9v13H70z" opacity=".85"/>'); },
    tile: function () { return svg(
      '<rect x="58" y="22" width="84" height="118" rx="12" fill="currentColor" fill-opacity=".1"/>'
      + '<circle cx="100" cy="54" r="13" fill="currentColor" fill-opacity=".5" stroke="none"/>'
      + '<circle cx="100" cy="82" r="13" fill="currentColor" fill-opacity=".28" stroke="none"/>'
      + '<circle cx="100" cy="110" r="13" fill="currentColor" fill-opacity=".5" stroke="none"/>'
      + '<rect x="26" y="64" width="36" height="98" rx="9" transform="rotate(-9 44 113)" opacity=".4"/>'
      + '<rect x="138" y="64" width="36" height="98" rx="9" transform="rotate(9 156 113)" opacity=".4"/>'); },
    /* 连连看：格阵 + 两块同图案 + 恰好两个拐点的连线（对应「最多 2 拐点」规则） */
    link: function () { return svg(
      rects([18, 62, 106, 150], [26, 70, 114], 36, 36, 6, '.10')
      + '<rect x="18" y="26" width="36" height="36" rx="6" fill="currentColor" fill-opacity=".55"/>'
      + '<rect x="150" y="114" width="36" height="36" rx="6" fill="currentColor" fill-opacity=".55"/>'
      + '<path d="M54 44h48v70h48" stroke-width="3" stroke-dasharray="7 6" opacity="1"/>'
      + '<circle cx="36" cy="44" r="8" fill="currentColor" fill-opacity=".9" stroke="none"/>'
      + '<circle cx="168" cy="132" r="8" fill="currentColor" fill-opacity=".9" stroke="none"/>'); },
    /* 模拟炒股：带上下影线的蜡烛组（与页面内 K 线同语义，单色相装饰不引入红绿） */
    chart: function () { return svg(
      '<path d="M16 156h168M16 156V20" opacity=".3"/>'
      + '<line x1="42" y1="34" x2="42" y2="130" opacity=".8"/>'
      + '<rect x="34" y="62" width="16" height="46" rx="1" fill="currentColor" fill-opacity=".55"/>'
      + '<line x1="84" y1="48" x2="84" y2="142" opacity=".8"/>'
      + '<rect x="76" y="86" width="16" height="40" rx="1" fill="currentColor" fill-opacity=".24"/>'
      + '<line x1="126" y1="26" x2="126" y2="118" opacity=".8"/>'
      + '<rect x="118" y="52" width="16" height="50" rx="1" fill="currentColor" fill-opacity=".55"/>'
      + '<line x1="168" y1="40" x2="168" y2="128" opacity=".8"/>'
      + '<rect x="160" y="72" width="16" height="38" rx="1" fill="currentColor" fill-opacity=".24"/>'
      + '<path d="M20 100h160" stroke-dasharray="4 6" opacity=".3"/>'); }
  };

  /* 本文件私有的精简转义：只转 & < > "（本文件的属性值一律双引号包裹，故不转单引号）。
   * 只服务封面模板，别拿去处理单引号包裹的属性上下文。 */
  function esc(s) { return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); }

  /* 生成一张封面：C 里的所有文本（含 tags）都过本文件 esc；只有静态标签与 SVG 是原始 HTML。
   * 2026-11-15 结构：`.cv-mini-row`（紧凑态那一行，完整态由 CSS 隐藏） + `.cv-full`
   * （原来的三栏，完整态 display:contents 保持原 grid 布局）。
   * 编号已全站删除：kicker 只留英文小标签（QUIZ / HONGBAO…），不再有「NN /」前缀。 */
  function html(c) {
    var tags = c.tags.map(function (t) { return '<span class="cv-tag">' + esc(t) + '</span>'; }).join('');
    var sub = c.lb ? '看榜单' : '玩法说明';
    var g = GO[c.v] || { sel: '.panel', text: '往下玩 ↓' };
    var arrow = function (s) { return esc(s).replace('↓', '<span class="cv-arrow">↓</span>'); };
    return '<div class="cv-mini-row">'
      + '<span class="cv-mini-kicker">' + esc(c.en) + '</span>'
      + '<b class="cv-mini-name">' + esc(c.name) + '</b>'
      + '<span class="cv-mini-best"><span data-cv-best-label>最佳</span> <b data-cv-best>—</b></span>'
      + '<span class="cv-mini-acts">'
      + '<button class="btn ghost cv-mini-toggle" type="button" aria-expanded="false">玩法说明</button>'
      + (c.lb ? '<button class="btn ghost cv-mini-lb" type="button" data-cv-sub="1" data-cv-lb="1">看榜单</button>' : '')
      + '</span></div>'
      + '<div class="cv-full">'
      + '<div class="cv-left">'
      + '<div class="cv-kicker">' + esc(c.en) + '</div>'
      + '<h2 class="cv-name">' + esc(c.name) + '</h2>'
      + '<p class="cv-lede">' + esc(c.lede) + '</p>'
      + '<div class="cv-tags">' + tags + '</div></div>'
      + '<div class="cv-art">' + (ART[c.art] ? ART[c.art]() : '') + '</div>'
      + '<div class="cv-right"><div class="cv-stat">'
      + '<div class="cv-stat-h">MY RECORD</div>'
      + '<div class="cv-stat-row"><span>段位</span><b data-cv-tier>—</b></div>'
      + '<div class="cv-stat-row"><span data-cv-best-label>个人最佳</span><b data-cv-best>—</b></div>'
      + '</div><div class="cv-cta">'
      + '<button class="btn ghost cv-jump" type="button" data-cv-go="1">' + arrow(g.text) + '</button>'
      + '<button class="btn ghost cv-jump sub" type="button" data-cv-sub="1" data-cv-lb="'
      + (c.lb ? '1' : '0') + '">' + arrow(sub + ' ↓') + '</button>'
      + '</div></div></div>';
  }

  /* 定位到该视图真实的主控件：滚动 → 聚焦 → 短暂高亮。
     mark=false（榜单/说明）只滚动，别给整块容器加焦点和光晕。
     绝不 .click()：抽卡扣分、开房建桌都要用户自己按。 */
  /* 候选选择器按逗号顺序取第一个「有高度」的（隐藏面板高度为 0，直接跳过）；
   * 非输入/按钮类元素会补 tabindex="-1" 才能 focus，收起高亮时不移除。 */
  function jumpTo(view, selectors, mark) {
    var scope = document.getElementById('view-' + view);
    if (!scope) return;
    var t = null;
    (selectors || '.panel').split(',').forEach(function (s) {
      if (t) return;
      var el = scope.querySelector(s.trim());
      if (el && el.getBoundingClientRect().height > 0) t = el;
    });
    if (!t) t = scope.querySelector('.panel');
    if (!t) return;
    t.scrollIntoView({ behavior: 'smooth', block: 'center' });
    if (!mark) return;
    if (t.tabIndex < 0 && !/^(INPUT|TEXTAREA|BUTTON|SELECT|A)$/.test(t.tagName)) {
      t.setAttribute('tabindex', '-1');
    }
    setTimeout(function () {
      try { t.focus({ preventScroll: true }); } catch (e) {}
      t.classList.add('cv-flash');
      setTimeout(function () { t.classList.remove('cv-flash'); }, 1500);
    }, 380);
  }

  /* 每个视图只装一次（已有 .cv 就跳过），插在 .view-head 之后；缺视图或缺 head 直接放弃。
   * 也就是说各视图的 .view-head 必须在首屏 DOM 里就存在，后插入的视图不会有封面。 */
  function install() {
    var seen = seenLoad();
    C.forEach(function (c) {
      var view = document.getElementById('view-' + c.v);
      if (!view || view.querySelector('.cv')) return;
      var head = view.querySelector('.view-head');
      if (!head) return;
      var box = document.createElement('div');
      box.className = 'cv';
      box.setAttribute('data-v', c.v);
      /* --cvh 是色相角（度），CSS 据它派生整块封面的配色 */
      box.style.setProperty('--cvh', c.hue);
      box.innerHTML = html(c);
      head.insertAdjacentElement('afterend', box);
      /* 首次进入给完整封面（桌面）；手机与回访直接紧凑条——真实控件本来就在首屏 */
      setMini(box, isPhone() || !!seen[c.v]);
      /* 「玩法说明」= 展开/收起同一份 DOM（纯 class 切换，零请求、不重渲染） */
      var tg = box.querySelector('.cv-mini-toggle');
      if (tg) tg.addEventListener('click', function (e) {
        e.stopPropagation();
        var open = box.classList.toggle('cv-open');
        tg.textContent = open ? '收起说明' : '玩法说明';
        tg.setAttribute('aria-expanded', open ? 'true' : 'false');
      });
      /* 两个按钮都只做定位，不代点：
       *   主 CTA（data-cv-go）= 首次完整封面上的导航（滚动+聚焦+短暂高亮，mark=true）；
       *   次 CTA（data-cv-sub）= 看榜单 / 玩法说明（只滚动，mark=false）。
       * 紧凑条与展开态里 .cv-cta 被 CSS 隐藏，所以主 CTA 天然不会出现在那两态。 */
      box.addEventListener('click', function (e) {
        var go = e.target.closest('[data-cv-go]');
        if (go) { jumpTo(c.v, (GO[c.v] || {}).sel || '.panel', true); return; }
        var sub = e.target.closest('[data-cv-sub]');
        if (sub) jumpTo(c.v, sub.getAttribute('data-cv-lb') === '1' ? '.lb' : '.section-sub, .panel', false);
      });
    });
    loadStats();
    /* 数据若已就绪（正常时序不会，但别漏）：直接套一次题数 */
    if (window.GQ_COUNTS) setQuizCount(window.GQ_COUNTS.questions);
  }

  /* ---------- 事实数字同源（DESIGN §11：禁止首页/封面/页头各写死一份） ----------
   * 题数由 boot.js 的 loadHomeData 算出后广播 `gq-data`（值 = S.QS.length），
   * 封面 quiz 的 lede 与 tags 在这里按同一份值重写，两态（完整/紧凑）共用同一份 C 表。 */
  function setQuizCount(n) {
    if (!n || n < 1) return;
    var c = byView('quiz');
    if (!c) return;
    c.lede = n + ' 道题，换一张不点名的特征卡。群里谁是什么类型，测完自己知道。';
    if (/题$/.test(c.tags[0] || '')) c.tags[0] = n + ' 题';
    else c.tags.unshift(n + ' 题');
    var box = coverOf('quiz');
    if (!box) return;
    var lede = box.querySelector('.cv-lede');
    if (lede) lede.textContent = c.lede;
    var tags = box.querySelector('.cv-tags');
    if (tags) tags.innerHTML = c.tags.map(function (t) { return '<span class="cv-tag">' + esc(t) + '</span>'; }).join('');
  }
  document.addEventListener('gq-data', function (e) {
    setQuizCount((e.detail || {}).questions);
  });

  /* 视图切换由 boot.js 的 showView 统一广播 `gq-view`：
   * 首次进入给完整封面（桌面），之后同一视图收成紧凑条；手机始终紧凑（可手动展开）。
   * 存储不可用 → seen 恒空 = 每次都当首次（安全降级，不清用户数据、不抛错）。 */
  document.addEventListener('gq-view', function (e) {
    var v = e.detail && e.detail.view;
    if (!v) return;
    var c = byView(v);
    if (!c) return;
    var box = coverOf(v);
    if (!box) return;
    var seen = seenLoad(), was = !!seen[v];
    if (!seen[v]) { seen[v] = 1; seenSave(seen); }
    setMini(box, isPhone() || was);
  });
  /* 桌面缩到手机宽度时无条件收紧凑（不反向展开：回访态由用户自己点开） */
  try {
    var mq = window.matchMedia('(max-width:760px)');
    if (mq.addEventListener) mq.addEventListener('change', function (m) {
      if (!m.matches) return;
      Array.prototype.forEach.call(document.querySelectorAll('.cv'), function (b) { setMini(b, true); });
    });
  } catch (e) {}

  /* 段位与最佳只读一次 profile；没登录 / 接口失败就保留 —，不影响封面其它部分 */
  /* 只读一次档案：localStorage 的 gq-pass 仅用来带上 id/sig（客户端数据不可信，服务端验签）；
   * 没登录 / 接口失败就保留 —，不阻塞封面其它部分的渲染。 */
  function loadStats() {
    var raw = null;
    try { raw = JSON.parse(localStorage.getItem('gq-pass') || 'null'); } catch (e) {}
    if (!raw || !raw.id || !raw.sig) return;
    fetch('/api/pass/profile', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pass: raw.id, sig: raw.sig })
    }).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d) paint(d); }).catch(function () {});
  }

  /* 回填档案响应：tiers 缺省 {}；gacha 特判显示图鉴 owned/total；
   * 只有 st 里真有该字段才写「个人最佳」，否则退回 note 提示（标签同步改成「提示」）。
   * 2026-11-15：紧凑条与完整封面各有一份 stat 节点，按 querySelectorAll 全部回填。 */
  function paint(d) {
    var tiers = d.tiers || {}, st = d.st || {};
    C.forEach(function (c) {
      var box = coverOf(c.v);
      if (!box) return;
      if (c.tier) {
        Array.prototype.forEach.call(box.querySelectorAll('[data-cv-tier]'), function (t) {
          t.textContent = tiers[c.tier] || '—';
        });
      }
      var best = '—', lab = '提示';
      if (c.v === 'gacha' && d.total) {
        best = (d.owned || 0) + ' / ' + d.total;
        lab = '图鉴';
      } else if (c.stat && st[c.stat[0]] != null) {
        best = st[c.stat[0]] + c.stat[1];
        /* 手速纪录口径混存：rt=本地反应时、老纪录=到包值（含网络），封面也标出来 */
        if (c.stat[0] === 'duel_best') {
          best += (st.duel_best_cal === 'rt' ? '（本地计时）' : '（含网络延迟）');
        }
        lab = '个人最佳';
      } else if (c.note) {
        best = c.note;
      }
      Array.prototype.forEach.call(box.querySelectorAll('[data-cv-best]'), function (b) { b.textContent = best; });
      Array.prototype.forEach.call(box.querySelectorAll('[data-cv-best-label]'), function (l) { l.textContent = lab; });
    });
  }

  /* 执行时机随加载方式而变（module 默认 defer，但仍可能早于 DOM 就绪）→ 按 readyState 决定 */
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', install);
  } else {
    install();
  }
})();
