'use strict';
/* wallet.js — 与主站站内积分绑定（「银证转账」模型）
 *
 * 绑定语义（用户需求：「和每位用户的积分绑定，先给每位玩家增加十万积分作为初始资金」）：
 *   ① 赠送（grant）：玩家首次进入子系统 → 主站给该通行证一次性 +GRANT_AMOUNT 积分
 *      （幂等：主站按 pid 记账只发一次；子系统本地标记 granted 防重复调用）
 *      → 子系统证券账户初始 cash = GRANT_AMOUNT（十万模拟点 = 十万积分）
 *   ② 转入（deposit）：站内积分 → 炒股账户现金（主站 pts 扣减，子系统 cash 增加）
 *   ③ 转出（withdraw）：炒股账户现金 → 站内积分（反向；手续费为 0，模拟盘教学）
 *   交易盈亏体现在证券账户 cash 中，随时可「转出」回到站内积分 —— 完整的积分绑定闭环。
 *
 * 通道：Node 子系统 → 主站 POST /api/stock2/wallet（app.py 在 gate 之前拦截的内部接口，
 * 校验共享密钥 X-Stock2-Key；见主站 app.py 的 _stock2_api 与 README-stock2.md 部署节）。
 *
 * 降级：STOCK2_MAIN_ENABLED=0 或主站接口不可达 → 本地纯模拟盘（不绑定，页面提示），
 * 子系统依旧可独立启用 —— 「和主站分离、可单独启用关闭」。
 */
const cfg = require('../config');

class Wallet {
  constructor() {
    this.enabled = cfg.MAIN_ENABLED;
    this.key = cfg.STOCK2_KEY;
  }

  /* 主站调用（内部密钥 + pass/sig 双重校验在主站侧完成） */
  async _callMain(action, extra) {
    if (!this.enabled) throw new Error('MAIN_DISABLED');
    const res = await fetch(cfg.MAIN_BASE + '/api/stock2/wallet', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Stock2-Key': this.key },
      body: JSON.stringify({ action, ...extra }),
      signal: AbortSignal.timeout(5000),
    });
    const d = await res.json();
    if (!res.ok) { const e = new Error(d.error || '主站接口错误'); e.code = res.status; throw e; }
    return d;
  }

  /* 首次进入：验证通行证 → 主站幂等赠送十万积分 → 本地开户并标记 */
  async enter(uid, pass, sig, name, accounts) {
    const u = accounts.ensure(uid, name);
    if (!this.enabled) {
      if (u.cash === 0) u.cash = cfg.START_CASH;   // 未绑定模式：直接发模拟点
      return { u, grantedNow: false, linked: false, mainPts: null };
    }
    if (!u.granted) {
      // 主站验签 + 幂等赠送（重复调用同一通行证只发一次）
      const d = await this._callMain('grant', { pass, sig, uid });
      u.granted = true;
      u.linked = true;
      u.name = d.name || u.name;
      u.cash = cfg.START_CASH;                     // 证券账户初始十万模拟点
      accounts._saveSoon();
      return { u, grantedNow: true, linked: true, mainPts: d.pts };
    }
    return { u, grantedNow: false, linked: true, mainPts: null };
  }

  /* 站内积分 → 炒股现金 */
  async deposit(uid, pass, sig, amount, accounts) {
    const u = accounts.getUser(uid);
    if (!u || !u.linked) throw new Error('账户未绑定主站积分');
    if (!(amount >= 100)) throw new Error('单次转入至少 100 点');
    const d = await this._callMain('deposit', { pass, sig, amount });
    u.cash += amount;                              // 主站已扣减积分，子系统入账
    accounts._saveSoon();
    return { pts: d.pts, cash: u.cash };
  }

  /* 炒股现金 → 站内积分 */
  async withdraw(uid, pass, sig, amount, accounts) {
    const u = accounts.getUser(uid);
    if (!u || !u.linked) throw new Error('账户未绑定主站积分');
    if (!(amount >= 100)) throw new Error('单次转出至少 100 点');
    if (u.cash < amount) throw new Error('炒股账户现金不足');
    u.cash -= amount;                              // 先占用现金，避免转出与交易重复使用余额
    try {
      const d = await this._callMain('withdraw', { pass, sig, amount });
      accounts._saveSoon();
      return { pts: d.pts, cash: u.cash };
    } catch (e) {
      u.cash += amount;
      throw e;
    }
  }

  /* 查询主站积分（页面顶部展示绑定状态） */
  async queryMainPts(pass, sig) {
    if (!this.enabled) return null;
    try { const d = await this._callMain('query', { pass, sig }); return d.pts; }
    catch (e) { return null; }
  }
}

module.exports = { Wallet };
