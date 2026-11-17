/* store.js — 共享状态层（前端拆分第 3 步，2026-11-06）
 * 全站跨模块共享的业务状态统一放这里；游戏私有状态（G/SPY/DUL/DRW/DDZ/MJ/CH/NM/SQ/MN/HB）
 * 留在各自模块，步 5 随游戏文件走。
 * 读写约定：任何模块直接 S.xxx 读写（对象属性可变）；步 5 起游戏文件 import { S } 即拿到同一份。
 * eslint 禁改性质：这里没有 getter/setter，保持最薄——要加派生值/通知机制时再演进。 */

export const S = {
  /* 身份与积分 */
  /* PASS 形状 {id, sig, name, uid, authed}；匿名为 id=null / authed=false。
   * sig 是服务端签名，前端只原样回传、从不校验；整份明文存 localStorage 的 `gq-pass`。
   * PTS 以服务端为准：只在拿到接口返回的 pts 后由 room.js 的 ptsSet 写入，
   * 本地任何地方都不要自增，否则会和下一拍响应打架。 */
  PASS:null, PTS:0,
  /* 荣誉标识（后台专属，2026-11-15）：{c:颜色令牌,pre:前缀,post:后缀,t:称号}；
   * 由 /api/pass/boot 下发，只在「自己的名字」场景用（顶栏弹窗/档案），别人的荣誉在各自 view 的 h 字段里。 */
  HONOR:null,
  /* boot 自愈标记（2026-11-08）：passBoot 失败时置 true——不改写 PASS（本地身份照常用），
   * hbLoop 见 true 就每 10s 重试 boot，成功后复位。服务端一抖不再把人踢回登录页。 */
  bootFailed:false,
  /* 今日收益曲线（/api/pass/boot 下发 {nominal,rate}，rate 0 = 已到顶档之上） */
  /* 实际赋值在 boot.js：S.CURVE = /api/pass/boot 响应里的 `d.earn`（不是顶层字段） */
  CURVE:null,

  /* 全站数据（服务端下发） */
  /* QS/TYPES/FEED/HIDDEN/STICKERS/TRIVIA 由 boot.js 的首屏批量 GET 填，
   * MESSAGES 由留言板接口刷新，ROOMS 由 /api/rooms 定时刷新。
   * 空数组只表示「还没加载」，渲染层别当「确实没有数据」的终态。 */
  QS:[], TYPES:[], HIDDEN:[], FEED:[], MESSAGES:[], SCORES:[], STICKERS:[], TRIVIA:[], ROOMS:[],

  /* 视图路由 */
  /* 当前视图 id，必须落在下面的 VIEWS 白名单里（对应 `#view-<id>`）。
   * 直接改这个字段不会切页面，切视图要调 boot.js 的 showView。 */
  view:'home',

  /* 小测 / 图鉴 / 抽卡 */
  /* 小测进度（idx/quizAnswers/scores）随答随存 localStorage `gq-quiz-progress`，刷新可续答；
   * owned 是贴纸 id→1 的集合，GPOOL/POOLS 是当前卡池名与池列表（/api/gacha/pools）。 */
  quizAnswers:[], idx:0, scores:{}, results:{}, owned:{}, GPOOL:'base', POOLS:null,

  /* 表情与外观 */
  /* STK 是贴纸 id→{file,name}（来自 /api/stickers）；msgStk 是留言板待发贴纸 id，
   * replyStk 以留言 id 为键记待发贴纸，空串 = 未选。MY_COSMETICS 是已购外观配置。 */
  STK:{}, MY_COSMETICS:{}, msgStk:'', replyStk:{},

  /* 留言板交互状态 */
  /* claimCard 是认领的角色卡 {id,name}，发留言时随 card 字段提交；openReplies 以留言 id
   * 为键记评论区是否展开；editingMsg/editingCmt 是正在编辑的对象 id。
   * lastByLane 实际属于小测（被放在这一组）：按 lane 记最后选中的维度 id，平票时用它定卡。 */
  claimCard:null, openReplies:{}, editingMsg:null, editingCmt:null, lastByLane:{main:null,hook:null},

  /* 常量配置 */
  /* LANES 是小测的分段（数据里目前只有 main；boot.js 还留着 'hook' 分段的渲染分支）；
   * VIEWS 是 showView 的白名单，新增视图必须同时有 `#view-<id>` 并加进这里；
   * RATES 只是「稀有度 → 概率权重」的展示用表（合计 1），真实概率与保底在服务端。 */
  LANES:['main'],
  VIEWS:['home','quiz','reaction','gacha','board','gomoku','spy','draw','duel','chimp','num','seq','mines','hb','ddz','mj','lianli','stocks','stocks2','liar','rogue','breakout','farm','profile'],
  RATES:[['SSR',.05],['SR',.18],['R',.32],['N',.45]],
};
