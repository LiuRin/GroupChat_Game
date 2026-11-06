/* store.js — 共享状态层（前端拆分第 3 步，2026-11-06）
 * 全站跨模块共享的业务状态统一放这里；游戏私有状态（G/SPY/DUL/DRW/DDZ/MJ/CH/NM/SQ/MN/HB）
 * 留在各自模块，步 5 随游戏文件走。
 * 读写约定：任何模块直接 S.xxx 读写（对象属性可变）；步 5 起游戏文件 import { S } 即拿到同一份。
 * eslint 禁改性质：这里没有 getter/setter，保持最薄——要加派生值/通知机制时再演进。 */

export const S = {
  /* 身份与积分 */
  PASS:null, PTS:0,
  /* 今日收益曲线（/api/pass/boot 下发 {nominal,rate}，rate 0 = 已到顶档之上） */
  CURVE:null,

  /* 全站数据（服务端下发） */
  QS:[], TYPES:[], HIDDEN:[], FEED:[], MESSAGES:[], SCORES:[], STICKERS:[], TRIVIA:[], ROOMS:[],

  /* 视图路由 */
  view:'home',

  /* 小测 / 图鉴 / 抽卡 */
  quizAnswers:[], idx:0, scores:{}, results:{}, owned:{}, GPOOL:'base', POOLS:null,

  /* 表情与外观 */
  STK:{}, MY_COSMETICS:{}, msgStk:'', replyStk:{},

  /* 留言板交互状态 */
  claimCard:null, openReplies:{}, editingMsg:null, editingCmt:null, lastByLane:{main:null,hook:null},

  /* 常量配置 */
  LANES:['main'],
  VIEWS:['home','quiz','reaction','gacha','board','gomoku','spy','draw','duel','chimp','num','seq','mines','hb','ddz','mj','profile'],
  RATES:[['SSR',.05],['SR',.18],['R',.32],['N',.45]],
};
