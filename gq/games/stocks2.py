# -*- coding: utf-8 -*-
"""gq.games.stocks2 -- 模拟炒股（完整版：多因子行情 + 订单簿撮合 + T+1 + 涨跌停 + 事件/停牌）

2026-11-14 由 stock2-dev 分支完善：取消积分绑定（模拟点独立记账），修复 v1→v2
迁移（正确读取位置 + 股票 ID 映射 + v1 独有股折现金）。单进程同端口，与主站
同一把 LOCK、同一份 state.json。

设计拍板（先读再改）：
  - **等值推进（懒推进）**：BUCKET_SECS 一个行情 tick（默认 60 秒，放慢更新频率；
    可用环境变量 STOCKS_BUCKET_SECS 覆盖做快速测试），TICKS_PER_DAY 个 tick =
    一个交易日。任何 state/order 请求都把市场从 checkpoint **逐 tick 等值
    推进**到当前 bucket 并落盘——行情跨刷新、跨重启保持，绝不「刷新重来」；
    推进频率被 bucket 天然限流（≤1 次/分钟/有人访问）。
  - **多因子模型**（对数收益逐 tick 叠加，全部确定性可重放）：
      大盘 regime（牛熊 AR(1)+漂移调制）→ 板块 AR(1) 联动（同板块相关性）→
      个股 = 板块β + 大盘残余 + MEAN_REVERT·log(中枢/价)（内在价值回归，根治
      v1 的无限漂移）+ 特质噪声·vol_eff（高位波动放大；蓝筹折减）
  - **事件系统**：个股公告（业绩/监管/回购/减持…跳空）、板块级政策（整板块跳变）、
    重大事项停牌（复牌补漂移）；停牌股不撮合、挂单自动撤回（FIX-6）。
  - **撮合**：做市商五档（深度随流通盘抖动）+ 玩家限价单价格-时间优先；
    大单冲击（做市商库存偏移推动 mid，衰减回归）；涨停封死卖档 / 跌停封死买档；
    新交易日开盘集合竞价（最大成交量原则一次撮合隔夜挂单）。
  - **T+1（A 股）**：买入当日 avail 不增；卖出所得进 frozen_cash，日切解冻。
    日切 avail = qty − 未成交卖单冻结量（FIX-2：不再直接恢复全部可卖——
    挂单与日切不能双重释放同一批股票）。
  - **冻结账本按委托精确记账（FIX-3）**：下单冻结 = 委托价本金 + 全额费用预留；
    部分成交按累计成交额只收佣金差额，剩余冻结 = 委托价剩余本金 + 未收佣金；
    撤单只退「冻结剩余」，最低佣金整笔委托只收一次
  - **身份（FIX-4）**：所有动作以 pass_id(payload)（pass+sig 验签）为唯一身份，
    账本按 pid 挂账，同进程内无 cookie/票据混用。
  - **持久化（FIX-5）**：挂单/冻结/持仓/交割单全部在 state.json——重启后市场
    checkpoint 与委托簿原样恢复（行情与挂单都不丢）。
  - **独立模拟点**：每人初始 100,000 模拟点（自动开户），与站内积分（pts）完全
    独立——不发放、不兑换、不互动。模拟盘教学定位，盈亏在模拟点内闭环。
  - **注册门禁**：order/cancel/favorite 只认注册通行证（R1 口径，路由内
    自查 registered_pass）；state 匿名可读（看盘/排行榜）。
  - **页内登录**：与主站同源，前端直接调 /api/auth/login|register——零后端改动。

路由（注册表兜底分发，app.py 零编辑；stocks2 是独立路由名，不与 main 的
游戏股 /api/stocks/ 混用，数据根也是独立的 data['stocks2']）：
  GET  /api/stocks2/state?pass=&sig=&sid=  行情快照 + 选中股明细（分时/K线/五档）+ 我的账户
  POST /api/stocks2/order                  限价委托 {sid, side, price, qty}
  POST /api/stocks2/cancel                 撤单 {oid}
  POST /api/stocks2/favorite               自选股 {sid}
"""
import hashlib
import math
import os
import time

from gq.auth import pass_id
from gq.points import check_ach, nameplate_of, pass_display, pass_record, st_inc, st_max
from gq.registry import register
from gq.store import LOCK, load_state, registered_pass, save_state

# ── 参数（调参速查：改这里即可）─────────────────────────────────────────
BUCKET_SECS = int(os.environ.get('STOCKS_BUCKET_SECS', '60'))  # 一个行情 tick 的真实秒数（放慢：60s）
TICKS_PER_DAY = int(os.environ.get('STOCKS_TICKS_PER_DAY', '240'))  # 每交易日 tick 数（1 tick ≈ 1 分钟行情）
HISTORY_DAYS = int(os.environ.get('STOCKS_HISTORY_DAYS', '130'))     # 预生成历史日线条数（K 线 ≥120 根）
START_CASH = 100000        # 开户赠送的炒股现金
FEE_RATE = 0.00025         # 佣金万 2.5（双边）
FEE_MIN = 5                # 单笔最低佣金
STAMP_TAX = 0.0005         # 印花税（卖出单边）
PRICE_LIMIT = 0.10         # 涨跌停 ±10%（日内硬钳制 + 委托越界废单）
UNIT = 100                 # 一手 100 股
MAX_ORDER_QTY = 10000      # 单笔委托上限（股）
MAX_OPEN_ORDERS = 20       # 每人在途委托上限
VOL_BASE = 0.0022          # 单 tick 特质波动基准（蓝筹档）
BUBBLE_REF = 0.35          # 高于中枢 35% 时波动放大到满倍率
MARKET_VOL = 0.0009        # 大盘单 tick 噪声
MARKET_DRIFT = 0.000006    # 大盘长期漂移（130 交易日 ≈ +20%，贴近宽基年化）
REGIME_SPEED = 0.0025      # 牛熊 regime 回归速度（越小周期越长）
REGIME_VOL = 0.018
SECTOR_VOL = 0.0016
SECTOR_BETA_M = 0.55       # 板块对大盘的跟随系数
SECTOR_AR = 0.985          # 板块 AR(1) 惯性
STOCK_BETA_S = 1.0         # 个股对板块的跟随系数
STOCK_BETA_M = 0.35        # 个股对大盘的残余敏感度
MEAN_REVERT = 0.004        # 价值回归强度 κ（根治无限漂移的关键）
VALUE_WALK = 0.0006        # 中枢慢速随机游走幅度
EVENT_P = 0.004            # 每 bucket 个股事件概率（日均约 1 次/股）
EVENT_SECTOR_P = 0.02      # 每日板块政策事件概率
EVENT_GAP_MAX = 0.06       # 事件跳空强度上限
HALT_P = 0.12              # 事件中「重大事项停牌」占比
HALT_DAYS_MIN, HALT_DAYS_MAX = 1, 3
SPREAD = 0.002             # 做市商买卖价差
DEPTH_BASE = 800           # 每档基准深度
IMPACT_K = 0.55            # 大单冲击系数
INVENTORY_PERSIST = 0.97   # 库存偏移衰减（冲击回归速度）
INVENTORY_CAP = 0.05       # 库存偏移上限
MAX_IDLE_BUCKETS = 20000   # 落后超过此数（长期无人访问）硬重同步，防开机巨卡

SECTORS = {
    'heavy':   {'name': '重工制造', 'beta': 1.10},
    'fashion': {'name': '服饰潮流', 'beta': 1.00},
    'consume': {'name': '消费餐饮', 'beta': 0.85},
    'media':   {'name': '传媒文娱', 'beta': 1.05},
    'tech':    {'name': '科技游戏', 'beta': 1.25},
    'finance': {'name': '金融能源', 'beta': 0.70},
}
# 股票池 16 只：群梗命名，名称联想自抽卡池表情包（sid 稳定——账户按 sid 挂账）
STOCK_DEFS = [
    {'sid': 'ALHS', 'name': '阿璃黑丝',   'sector': 'fashion', 'base': 15.0, 'vol': 2.0, 'blue': False, 'cap': 3.0},
    {'sid': 'LLZN', 'name': '琉璃智造',   'sector': 'heavy',   'base': 42.0, 'vol': 0.8, 'blue': True,  'cap': 12.0},
    {'sid': 'FYSH', 'name': '肥鱼海鲜',   'sector': 'consume', 'base': 8.8,  'vol': 1.2, 'blue': False, 'cap': 4.0},
    {'sid': 'HGCM', 'name': '红果传媒',   'sector': 'media',   'base': 21.0, 'vol': 1.3, 'blue': False, 'cap': 5.0},
    {'sid': 'BDMC', 'name': '绊倒猫宠物', 'sector': 'consume', 'base': 15.2, 'vol': 1.1, 'blue': False, 'cap': 3.5},
    {'sid': 'MYKJ', 'name': '摸鱼科技',   'sector': 'tech',    'base': 33.3, 'vol': 1.8, 'blue': False, 'cap': 6.0},
    {'sid': 'OQCK', 'name': '鸥气抽卡',   'sector': 'tech',    'base': 6.6,  'vol': 2.4, 'blue': False, 'cap': 2.0},
    {'sid': 'MJGL', 'name': '麻将馆连锁', 'sector': 'media',   'base': 25.6, 'vol': 0.7, 'blue': True,  'cap': 8.0},
    {'sid': 'ZYSQ', 'name': '小凛重工',   'sector': 'heavy',   'base': 19.9, 'vol': 1.0, 'blue': False, 'cap': 5.0},
    {'sid': 'YPSX', 'name': '音符传媒',   'sector': 'media',   'base': 27.5, 'vol': 1.2, 'blue': False, 'cap': 4.5},
    {'sid': 'QYZQ', 'name': '群友证券',   'sector': 'finance', 'base': 11.1, 'vol': 1.5, 'blue': False, 'cap': 9.0},
    {'sid': 'MYYH', 'name': '冒泡银行',   'sector': 'finance', 'base': 9.9,  'vol': 0.6, 'blue': True,  'cap': 15.0},
    {'sid': 'LLYH', 'name': '龙角宇航',   'sector': 'heavy',   'base': 55.0, 'vol': 2.1, 'blue': False, 'cap': 2.5},
    {'sid': 'HSIG', 'name': '灰调洋装',   'sector': 'fashion', 'base': 7.7,  'vol': 1.4, 'blue': False, 'cap': 3.0},
    {'sid': 'FYHG', 'name': '下班火锅',   'sector': 'consume', 'base': 13.5, 'vol': 1.0, 'blue': False, 'cap': 5.5},
    {'sid': 'NFNY', 'name': '凪风能源',   'sector': 'finance', 'base': 16.8, 'vol': 1.1, 'blue': False, 'cap': 7.0},
]
STOCK_BY_ID = {s['sid']: s for s in STOCK_DEFS}

EVENT_TYPES = [
    {'t': '业绩预告', 'bias': 1,  'txt': '发布业绩预增公告，预计净利润同比大幅增长'},
    {'t': '业绩预告', 'bias': -1, 'txt': '发布业绩预亏公告，净利润同比下滑'},
    {'t': '中标',     'bias': 1,  'txt': '公告中标重大合同，金额创历史新高'},
    {'t': '监管',     'bias': -1, 'txt': '收到监管函，涉嫌信息披露违规'},
    {'t': '回购',     'bias': 1,  'txt': '公告股份回购方案，彰显管理层信心'},
    {'t': '减持',     'bias': -1, 'txt': '大股东计划减持不超过 2% 股份'},
    {'t': '高送转',   'bias': 1,  'txt': '披露利润分配预案，拟 10 转 4 派 2'},
    {'t': '合作',     'bias': 1,  'txt': '与头部大厂签署战略合作框架协议'},
    {'t': '诉讼',     'bias': -1, 'txt': '涉及重大诉讼，涉案金额占净资产 15%'},
]
SECTOR_EVENTS = [
    {'t': '政策利好', 'bias': 1,  'txt': '行业迎来重磅政策支持，板块景气度上行'},
    {'t': '政策利空', 'bias': -1, 'txt': '监管新规落地，板块短期承压'},
    {'t': '产业规划', 'bias': 1,  'txt': '纳入国家级产业规划，长期逻辑强化'},
]


def _gauss(seed, k):
    """确定性标准正态：blake2b(seed|bucket) → Box-Muller。同 seed 同 bucket 同值，
    任意 checkpoint 重放结果一致（行情可重放、跨重启一致）。"""
    h = hashlib.blake2b(('%s|%d' % (seed, k)).encode(), digest_size=8).digest()
    u1 = (int.from_bytes(h[:4], 'big') + 1) / 4294967297.0
    u2 = int.from_bytes(h[4:], 'big') / 4294967296.0
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


def _kg(key):
    """单参数确定性高斯（等价 _gauss 的 keyed 便捷形态）：blake2b(key) → Box-Muller。"""
    h = _h4(key)
    u1 = (h % 1000000 + 1) / 1000001.0
    u2 = ((h // 1000000) % 1000000 + 1) / 1000001.0
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


def _h4(key):
    """均匀 32bit 哈希（事件触发判定用）。"""
    return int.from_bytes(hashlib.blake2b(key.encode(), digest_size=4).digest(), 'big')


def _r2(x):
    return round(x * 100) / 100


def _commission(amount):
    return _r2(max(FEE_MIN, amount * FEE_RATE)) if amount else 0.0


def _buy_frozen(o):
    """剩余本金 + 整笔委托累计佣金上限的未收部分"""
    principal = o['price'] * (o['qty'] - o['filled'])
    fee = max(0.0, _commission(o['filled_amount'] + principal) - o['commission_paid'])
    return _r2(principal + fee) if principal else 0.0


def _migrate_order_fees(root):
    """旧在途委托用交割单补累计值；记录已截断的部分委托撤余量，不猜历史费用。
    载入兼容契约顺带补齐所有旧委托缺的视图字段（ts/day/name——stocks_view
    直接下标读，旧委托缺了会 KeyError），只补缺、changed 落盘一次。"""
    changed = False
    for o in root.get('orders', {}).values():
        for k, v in (('ts', 0), ('day', 0), ('name', '')):
            if k not in o:
                o[k] = v
                changed = True
        if o['status'] not in ('已报', '部成') or 'filled_amount' in o:
            continue
        changed = True
        port = _port(root, o['uid'])
        trades = [t for t in port['trades'] if t['oid'] == o['oid']]
        if sum(t['qty'] for t in trades) != o['filled']:
            _unfreeze(root, o, o['qty'] - o['filled'])
            o['status'] = '已撤'
            o['note'] = '佣金规则更新，历史交割记录不全，剩余委托已撤回'
            continue
        o['filled_amount'] = _r2(sum(t['amount'] for t in trades))
        o['commission_paid'] = _r2(sum(t['commission'] for t in trades))
        if o['side'] == 'buy':
            frozen = _buy_frozen(o)
            port['cash'] = _r2(port['cash'] + o['frozen'] - frozen)
            o['frozen'] = frozen
    return changed


# ── 行情引擎（全部在 LOCK 内调用；懒推进 + 逐 tick 等值推进）─────────────
def _market(data):
    """取（必要时初始化）行情状态。初始化时预生成 HISTORY_DAYS 根日线
    （130×240×16 次因子计算，一次性约 1 秒；之后只做增量推进）。
    数据根是 data['stocks2']——与 main 的游戏股 data['stocks'] 彻底隔离，
    两个炒股模块共用谁先访问谁占坑、另一个 500 的历史到此为止。"""
    root = data.setdefault('stocks2', {})
    mkt = root.get('market')
    if mkt and mkt.get('stocks'):
        return mkt
    mkt = {
        'bucket': int(time.time() // BUCKET_SECS) - HISTORY_DAYS * TICKS_PER_DAY,
        'day': 0, 'tick': 0, 'regime': 0.0,
        'mlog': 0.0, 'mlog_prev': 0.0,
        'sar': {k: 0.0 for k in SECTORS},
        'slog': {k: 0.0 for k in SECTORS}, 'slog_prev': {k: 0.0 for k in SECTORS},
        'stocks': {d['sid']: {
            'lv': math.log(d['base']), 'lf': math.log(d['base']), 'lpc': math.log(d['base']),
            'last': d['base'], 'halted': False, 'halt_until': 0, 'jump': 0.0,
            'day_open': None, 'high': None, 'low': None, 'day_vol': 0,
            'hist': [], 'bars': []} for d in STOCK_DEFS},
        'inv': {d['sid']: 0.0 for d in STOCK_DEFS},
        'ann': [], 'dayBars': [],
    }
    root['market'] = mkt
    for _ in range(HISTORY_DAYS):          # 预生成历史（无挂单无成交）
        _advance(mkt, mkt['bucket'] + TICKS_PER_DAY, {}, root)
    mkt['ann'] = []                        # 预生成期间的公告清空
    return mkt


def _advance(mkt, target_b, trade_vol, root):
    """把市场从 checkpoint 逐 tick **等值推进**到 target_b（撮合在推进中完成）。

    trade_vol: {sid: 本 bucket 玩家成交量}——由撮合回填到当前分时。
    """
    orders = root.setdefault('orders', {})
    advanced = False
    guard = 0
    while mkt['bucket'] < target_b:
        mkt['bucket'] += 1
        advanced = True
        k = mkt['bucket']
        mkt['tick'] += 1
        first = mkt['tick'] == 1
        # ① 大盘：牛熊 regime AR(1) + 漂移调制 + 日内噪声
        mkt['regime'] = mkt['regime'] * (1 - REGIME_SPEED) + REGIME_VOL * _gauss('mkt-regime', k)
        bull = 1 if mkt['regime'] > 0 else -1
        market_ret = MARKET_DRIFT * (1 + bull * 1.5) + mkt['regime'] * 0.00008 \
            + MARKET_VOL * _gauss('mkt', k)
        mkt['mlog'] += market_ret
        # ② 板块 AR(1)（同板块相关性来源）
        for key in SECTORS:
            mkt['sar'][key] = mkt['sar'][key] * SECTOR_AR + 0.0002 * _gauss('sar-' + key, k)
            ret = SECTOR_BETA_M * market_ret + mkt['sar'][key] + SECTOR_VOL * _gauss('sec-' + key, k)
            mkt['slog'][key] += ret
            SECTORS[key]['_ret'] = ret
        # ③ 个股：公允价演化 + 涨跌停硬钳制 + 分时/量
        for d in STOCK_DEFS:
            st = mkt['stocks'][d['sid']]
            if st['halted']:
                st['hist'].append({'b': mkt['tick'], 'p': st['last'], 'v': 0, 'halt': 1})
                continue
            sec = SECTORS[d['sector']]
            bubble = max(0.0, st['lf'] - st['lv'])
            vol_eff = d['vol'] * VOL_BASE * (1 + 1.5 * min(1.0, bubble / BUBBLE_REF)) \
                * (0.6 if d['blue'] else 1.0)
            beta_s = STOCK_BETA_S * (1.8 if d['sid'] == 'QYZQ' else 1.0)   # 券商旗手 β 极高
            st['lf'] += beta_s * sec['_ret'] + STOCK_BETA_M * market_ret \
                + MEAN_REVERT * (st['lv'] - st['lf']) \
                + vol_eff * _gauss('fx-' + d['sid'], k)
            prev_c = math.exp(st['lpc'])
            up = round(prev_c * (1 + PRICE_LIMIT), 2)
            dn = round(prev_c * (1 - PRICE_LIMIT), 2)
            st['last'] = max(0.5, round(math.exp(st['lf']) * 100) / 100)
            if st['last'] >= up:            # 涨跌停硬钳制（A 股 ±10%）
                st['last'] = up
            elif st['last'] <= dn:
                st['last'] = dn
            st['lf'] = math.log(st['last'])
            if first and st['day_open'] is None:
                st['day_open'] = st['last']
                st['high'] = st['last']
                st['low'] = st['last']
            vol = max(30, round(d['cap'] * 1e6 * (0.010 + 0.012 * d['vol']) / TICKS_PER_DAY
                                * (0.55 + 0.9 * abs(_gauss('v-' + d['sid'], k)))) + trade_vol.get(d['sid'], 0))
            st['day_vol'] += vol
            st['hist'].append({'b': mkt['tick'], 'p': st['last'], 'v': vol})
            del st['hist'][:-TICKS_PER_DAY]
            if st['day_open'] is not None:
                st['high'] = max(st['high'], st['last'])
                st['low'] = min(st['low'], st['last'])
        # ④ 事件（公告/停牌/板块政策）
        _events(mkt, root, orders)
        # ⑤ 撮合（做市商五档 + 玩家价格-时间优先；停牌股跳过）
        _match(mkt, root, orders, trade_vol)
        # ⑥ 日切
        if mkt['tick'] >= TICKS_PER_DAY:
            _settle(mkt, root, orders)
        guard += 1
        if guard > MAX_IDLE_BUCKETS + TICKS_PER_DAY * 2:
            return advanced                 # 理论不可达的保险丝
    return advanced                        # 有无推进（调用方据此决定是否落盘）


def _events(mkt, root, orders):
    """事件系统：板块级政策（每日首 bucket 判定）+ 个股公告（逐 bucket 判定）。"""
    if mkt['tick'] == 1 and (_h4('secev-draw-%d' % mkt['day']) % 10000) / 10000.0 < EVENT_SECTOR_P:
        keys = list(SECTORS.keys())
        key = keys[_h4('secev-k-%d' % mkt['day']) % len(keys)]
        tpl = SECTOR_EVENTS[_h4('secev-t-%d' % mkt['day']) % len(SECTOR_EVENTS)]
        strength = (0.35 + 0.65 * (_h4('secev-s-%d' % mkt['day']) % 1000) / 1000.0) * EVENT_GAP_MAX * tpl['bias']
        for d in STOCK_DEFS:
            st = mkt['stocks'][d['sid']]
            if d['sector'] != key or st['halted']:
                continue
            st['lv'] += strength * (0.7 + 0.6 * (_h4('secev-m-%s-%d' % (d['sid'], mkt['day'])) % 1000) / 1000.0)
            st['lf'] += strength * 0.6
        _ann(mkt, {'day': mkt['day'], 'type': tpl['t'], 'level': 'sector', 'sector': SECTORS[key]['name'],
                   'text': '【%s】%s板块：%s（板块%s %.1f%%）' % (
                       tpl['t'], SECTORS[key]['name'], tpl['txt'],
                       '利好' if strength > 0 else '承压', abs(strength * 100))})
    for d in STOCK_DEFS:
        st = mkt['stocks'][d['sid']]
        if st['halted'] or (_h4('ev-%s-%d' % (d['sid'], mkt['bucket'])) % 10000) / 10000.0 >= EVENT_P:
            continue
        tpl = EVENT_TYPES[_h4('evt-%s-%d' % (d['sid'], mkt['bucket'])) % len(EVENT_TYPES)]
        strength = (0.3 + 0.7 * (_h4('evs-%s-%d' % (d['sid'], mkt['bucket'])) % 1000) / 1000.0) * EVENT_GAP_MAX * tpl['bias']
        if (_h4('evh-%s-%d' % (d['sid'], mkt['bucket'])) % 10000) / 10000.0 < HALT_P:
            # 重大事项停牌：跳空推迟至复牌；挂单自动撤回（FIX-6：停牌旧委托不再成交）
            st['halted'] = True
            st['halt_until'] = mkt['day'] + HALT_DAYS_MIN + _h4('evhd-%s-%d' % (d['sid'], mkt['bucket'])) % (HALT_DAYS_MAX - HALT_DAYS_MIN + 1)
            st['jump'] = strength
            _cancel_all_for_stock(root, orders, d['sid'], '停牌')
            _ann(mkt, {'day': mkt['day'], 'type': '停牌', 'level': 'stock', 'sid': d['sid'],
                       'name': d['name'],
                       'text': '【停牌】%s：%s，股票停牌，复牌时间另行公告' % (d['name'], tpl['txt'])})
            continue
        st['lv'] += strength
        st['lf'] += strength * 0.75
        _ann(mkt, {'day': mkt['day'], 'type': tpl['t'], 'level': 'stock', 'sid': d['sid'],
                   'name': d['name'], 'text': '【%s】%s：%s' % (tpl['t'], d['name'], tpl['txt'])})


def _ann(mkt, a):
    a = dict(a, ts=time.time())
    mkt['ann'].insert(0, a)
    del mkt['ann'][20:]


def _settle(mkt, root, orders):
    """日切：聚合日线、复牌补漂移、涨跌停基准更新、T+1 解冻（FIX-2）、资产曲线。"""
    day = mkt['day']
    for d in STOCK_DEFS:
        st = mkt['stocks'][d['sid']]
        if st['halted'] and day >= st['halt_until']:
            st['halted'] = False
            sec_ret = SECTORS[d['sector']].get('_ret', 0.0)
            jump = (st['jump'] or 0.0) + sec_ret * 5
            st['lv'] += st['jump'] or 0.0
            st['lf'] += jump
            st['jump'] = 0.0
            st['last'] = max(0.5, round(math.exp(st['lf']) * 100) / 100)
            st['lf'] = math.log(st['last'])
            _ann(mkt, {'day': day, 'type': '复牌', 'level': 'stock', 'sid': d['sid'],
                       'name': d['name'], 'text': '【复牌】%s：重大事项公告完毕，今日复牌交易' % d['name']})
        close = st['last']
        st['bars'].append({'d': day,
                           'o': st['day_open'] if st['day_open'] is not None else close,
                           'h': st['high'] if st['high'] is not None else close,
                           'l': st['low'] if st['low'] is not None else close,
                           'c': close, 'v': st['day_vol']})
        del st['bars'][:-400]
        st['lpc'] = math.log(close)
        st['last'] = close
        st['hist'] = []
        st['day_open'] = None
        st['high'] = None
        st['low'] = None
        st['day_vol'] = 0
    mkt['mlog_prev'] = mkt['mlog']
    for k in SECTORS:
        mkt['slog_prev'][k] = mkt['slog'][k]
    ports = root.setdefault('ports', {})
    for pid, port in ports.items():
        # 卖出资金 T+1 解冻
        port['cash'] = _r2(port['cash'] + port.get('frozen_cash', 0.0))
        port['frozen_cash'] = 0.0
        # FIX-2：avail = qty − 未成交卖单冻结量（在途卖单继续占用股票，不双重释放）
        for sid, pos in port['positions'].items():
            frozen_sell = sum(o['qty'] - o['filled'] for o in orders.values()
                              if o['uid'] == pid and o['sid'] == sid and o['side'] == 'sell'
                              and o['status'] in ('已报', '部成'))
            pos['avail'] = max(0, pos['qty'] - frozen_sell)
        total = _total(port, mkt, orders, pid)
        port['day_assets'].append({'day': day, 'total': round(total, 2)})
        del port['day_assets'][:-200]
    root['dragon_acc'] = {}
    mkt['day'] += 1
    mkt['tick'] = 0


def _total(port, mkt, orders=None, pid=None):
    """总资产 = 现金 + 卖出所得冻结 + 买入在途冻结 + 持仓市值。

    买入冻结记在订单 o['frozen'] 上（FIX-3 资金流），不进 port['frozen_cash']——
    挂单期间这笔钱在订单簿里,不计入就会「凭空缩水」（撤单前 ret 显示偏低）。
    """
    frozen_buy = 0.0
    if orders is not None and pid:
        frozen_buy = sum(o.get('frozen', 0.0) for o in orders.values()
                         if o.get('uid') == pid and o['side'] == 'buy'
                         and o['status'] in ('已报', '部成'))
    return port['cash'] + port.get('frozen_cash', 0.0) + frozen_buy + sum(
        (mkt['stocks'].get(sid, {}).get('last', 0) or 0) * pos['qty']
        for sid, pos in port['positions'].items())


# ── 撮合（做市商五档 + 玩家价格-时间优先；每 bucket 一次）────────────────
def _quote(mkt, sid):
    d = STOCK_BY_ID[sid]
    st = mkt['stocks'][sid]
    mid = max(0.5, _r2(st['last'] * (1 + mkt['inv'].get(sid, 0.0))))
    prev = round(math.exp(st['lpc']) * 100) / 100
    up = round(prev * (1 + PRICE_LIMIT), 2)
    dn = round(prev * (1 - PRICE_LIMIT), 2)
    at_up, at_dn = mid >= up, mid <= dn
    scale = d['cap'] * 120
    asks, bids = [], []
    for i in range(1, 6):
        jitter = 0.6 + 0.8 * abs(_gauss('dep-%s-%d-%d' % (sid, mkt['day'], mkt['tick']), i))
        qty = max(60, round(DEPTH_BASE * scale / 800 * jitter))
        if not at_up:
            asks.append({'price': _r2(mid * (1 + SPREAD * i * 0.6)), 'qty': qty})
        if not at_dn:
            bids.append({'price': _r2(mid * (1 - SPREAD * i * 0.6)), 'qty': qty})
    seal = round(scale * (3 + 4 * abs(_kg('seal-%s-%d' % (sid, mkt['day'])))))
    return {'mid': mid, 'asks': asks, 'bids': bids, 'up': up, 'dn': dn,
            'at_up': at_up, 'at_dn': at_dn, 'seal': seal}


def _live_orders(root, sid):
    """簿内未成交委托（价格-时间优先排序后的列表对）。"""
    buys, sells = [], []
    for oid, o in root.setdefault('orders', {}).items():
        if o['sid'] != sid or o['status'] not in ('已报', '部成'):
            continue
        (buys if o['side'] == 'buy' else sells).append(o)
    buys.sort(key=lambda o: (-o['price'], o['ts']))
    sells.sort(key=lambda o: (o['price'], o['ts']))
    return buys, sells


def _match(mkt, root, orders, trade_vol):
    """每 bucket 逐股撮合：先做市商档（大单吃穿多档→冲击），再玩家对玩家交叉单。"""
    for d in STOCK_DEFS:
        sid = d['sid']
        st = mkt['stocks'][sid]
        if st['halted']:
            continue        # FIX-6：停牌股一律不撮合（挂单在停牌事件时已自动撤回）
        q = _quote(mkt, sid)
        buys, sells = _live_orders(root, sid)
        for o in buys:
            rem = o['qty'] - o['filled']
            for lv in q['asks']:
                if rem <= 0 or o['price'] < lv['price']:
                    break
                chunk = min(rem, lv['qty'])
                if chunk > 0:
                    _exec(mkt, root, orders, o, lv['price'], chunk, q, trade_vol)
                    lv['qty'] -= chunk
                    rem -= chunk
        for o in sells:
            rem = o['qty'] - o['filled']
            for lv in q['bids']:
                if rem <= 0 or o['price'] > lv['price']:
                    break
                chunk = min(rem, lv['qty'])
                if chunk > 0:
                    _exec(mkt, root, orders, o, lv['price'], chunk, q, trade_vol)
                    lv['qty'] -= chunk
                    rem -= chunk
        # 玩家对玩家：交叉即成交，价取先挂方委托价（时间优先）
        for b in buys:
            rem = b['qty'] - b['filled']
            if rem <= 0:
                continue
            for s in sells:
                srem = s['qty'] - s['filled']
                if srem <= 0 or s['uid'] == b['uid']:
                    continue
                if s['price'] > b['price']:
                    break
                chunk = min(rem, srem)
                px = s['price'] if s['ts'] <= b['ts'] else b['price']
                _exec(mkt, root, orders, b, px, chunk, q, trade_vol)
                _exec(mkt, root, orders, s, px, chunk, q, trade_vol)
                rem -= chunk


def _exec(mkt, root, orders, o, price, chunk, q, trade_vol):
    """成交执行：累计佣金差额 → 剩余委托冻结 → 持仓/资金 → 交割单 → 冲击/量"""
    port = _port(root, o['uid'])
    amount = _r2(price * chunk)
    o['filled_amount'] = _r2(o['filled_amount'] + amount)
    commission = _r2(max(0.0, _commission(o['filled_amount']) - o['commission_paid']))
    o['commission_paid'] = _r2(o['commission_paid'] + commission)
    o['filled'] += chunk
    frozen = _buy_frozen(o) if o['side'] == 'buy' else 0.0
    frozen_used = _r2(o['frozen'] - frozen)
    if o['side'] == 'buy':
        port['cash'] = _r2(port['cash'] + frozen_used - (amount + commission))
        pos = port['positions'].setdefault(o['sid'], {'qty': 0, 'avail': 0, 'cost': 0.0})
        pos['cost'] = round((pos['cost'] * pos['qty'] + price * chunk + commission)
                            / (pos['qty'] + chunk), 4)
        pos['qty'] += chunk                                    # T+1：avail 不增
    else:
        tax = _r2(amount * STAMP_TAX)
        pos = port['positions'].get(o['sid'])
        cost = pos['cost'] if pos else o.get('cost', price)
        if pos:
            pos['qty'] -= chunk                                # avail 已在委托时冻结
            if pos['qty'] <= 0:
                port['positions'].pop(o['sid'], None)
        port['frozen_cash'] = _r2(port.get('frozen_cash', 0.0) + amount - commission - tax)
        port['realized'] = _r2(port['realized'] + (price - cost) * chunk)
    o['frozen'] = frozen
    o['status'] = '已成' if o['filled'] >= o['qty'] else '部成'
    port['fees'] = _r2(port['fees'] + commission + (tax if o['side'] == 'sell' else 0))
    trade = {'no': len(port['trades']) + 1, 'ts': time.time(), 'day': mkt['day'],
             'oid': o['oid'], 'sid': o['sid'], 'name': o['name'], 'side': o['side'],
             'price': price, 'qty': chunk, 'amount': _r2(amount),
             'commission': _r2(commission),
             'tax': _r2(tax if o['side'] == 'sell' else 0)}
    port['trades'].append(trade)
    del port['trades'][:-300]
    # 大单冲击：库存偏移（买抬卖压），衰减回归——推动 mid 即推动价格
    inv = mkt['inv'].get(o['sid'], 0.0)
    th = DEPTH_BASE * STOCK_BY_ID[o['sid']]['cap'] * 3
    direction = 1 if o['side'] == 'buy' else -1
    mkt['inv'][o['sid']] = max(-INVENTORY_CAP, min(INVENTORY_CAP,
        inv + direction * IMPACT_K * math.log(1 + chunk / th)))
    # 成交量回填当前分时 + 龙虎榜累计
    st = mkt['stocks'][o['sid']]
    if st['hist'] and st['hist'][-1]['b'] == mkt['tick']:
        st['hist'][-1]['v'] += chunk
        st['day_vol'] += chunk
    acc = root.setdefault('dragon_acc', {})
    acc[o['uid']] = acc.get(o['uid'], 0.0) + amount


def _freeze(root, order):
    """下单冻结（FIX-3：本金 + 全额费用预留，一次性冻结）。"""
    port = _port(root, order['uid'])
    if order['side'] == 'buy':
        port['cash'] = _r2(port['cash'] - order['frozen'])
    else:
        pos = port['positions'].get(order['sid'])
        if pos:
            pos['avail'] -= (order['qty'] - order['filled'])


def _unfreeze(root, o, qty):
    """撤单/撤回：只退「冻结剩余」（FIX-3：不再按剩余量重算最低佣金——多退根源）。"""
    port = _port(root, o['uid'])
    if o['side'] == 'buy':
        port['cash'] = _r2(port['cash'] + o['frozen'])
        o['frozen'] = 0.0
    else:
        pos = port['positions'].get(o['sid'])
        if pos:
            pos['avail'] += qty


def _cancel_all_for_stock(root, orders, sid, reason):
    """撤回某股全部未成交委托（FIX-6：停牌时自动撤回，退冻结精确）。"""
    for oid, o in list(orders.items()):
        if o['sid'] != sid or o['status'] not in ('已报', '部成'):
            continue
        _unfreeze(root, o, o['qty'] - o['filled'])
        o['status'] = '已撤'
        o['note'] = reason


# ── 视图 ────────────────────────────────────────────────────────────────
def _positions_snapshot(mkt):
    return {sid: st['last'] for sid, st in mkt['stocks'].items()}


def _mv(port, mkt):
    """持仓市值 = Σ 持股×现价。"""
    return sum((mkt['stocks'].get(sid, {}).get('last', 0) or 0) * pos['qty']
               for sid, pos in port['positions'].items())


def _bookQueue(data, sid):
    """簿内玩家挂单按价位聚合（五档盘口的「群友挂单排队」）。"""
    pb, ps = {}, {}
    for oid, o in root_orders(data).items():
        if o['sid'] != sid or o['status'] not in ('已报', '部成'):
            continue
        rem = o['qty'] - o['filled']
        t = pb if o['side'] == 'buy' else ps
        t[o['price']] = t.get(o['price'], 0) + rem
    return {'bids': pb, 'asks': ps}


def stocks_view(data, pid, sel_sid):
    mkt = _market(data)
    idx_chg = round((math.exp(mkt['mlog']) / math.exp(mkt['mlog_prev']) - 1) * 10000) / 100
    market = []
    for d in STOCK_DEFS:
        st = mkt['stocks'][d['sid']]
        prev = round(math.exp(st['lpc']) * 100) / 100
        chg = 0.0 if st['day_open'] is None else round((st['last'] / prev - 1) * 10000) / 100
        mins = max(1, mkt['tick'])
        bars = (st['bars'] or [])[-5:]
        base = sum(b['v'] for b in bars) / len(bars) / TICKS_PER_DAY if bars else 0
        vr = round((st['day_vol'] / mins) / base, 2) if base > 0 else 1.0
        market.append({'sid': d['sid'], 'name': d['name'], 'sector': SECTORS[d['sector']]['name'],
                       'price': st['last'], 'prevClose': prev,
                       'open': st['day_open'], 'high': st['high'], 'low': st['low'],
                       'vol': st['day_vol'],
                       'turnover': round(st['day_vol'] / (d['cap'] * 1e6) * 10000) / 100,
                       'volRatio': vr, 'chg': chg, 'halted': st['halted'],
                       'upLimit': round(prev * (1 + PRICE_LIMIT), 2),
                       'dnLimit': round(prev * (1 - PRICE_LIMIT), 2),
                       'volMult': d['vol']})
    up = sum(1 for x in market if not x['halted'] and x['chg'] > 0)
    dn = sum(1 for x in market if not x['halted'] and x['chg'] < 0)
    st = mkt['stocks'][sel_sid]
    sel = {'sid': sel_sid, 'name': STOCK_BY_ID[sel_sid]['name'],
           'ticks': st['hist'][-TICKS_PER_DAY:], 'halted': st['halted'],
           'bars': (st['bars'] or [])[-160:],
           'book': _quote(mkt, sel_sid),
           'queue': _bookQueue(data, sel_sid)}
    orders_all = []
    me = None
    if pid:
        port = _port(data['stocks2'], pid)
        holdings = []
        for sid_, pos in sorted(port['positions'].items()):
            px = mkt['stocks'][sid_]['last']
            holdings.append({'sid': sid_, 'name': STOCK_BY_ID[sid_]['name'], 'qty': pos['qty'],
                             'avail': pos['avail'], 'cost': _r2(pos['cost']), 'price': px,
                             'mv': _r2(px * pos['qty']), 'pl': _r2((px - pos['cost']) * pos['qty'])})
        holdings.sort(key=lambda x: -x['mv'])
        total = _total(port, mkt, root_orders(data), pid)
        me = {'cash': _r2(port['cash']), 'frozenCash': _r2(port.get('frozen_cash', 0.0)),
              'availCash': _r2(port['cash']),   # 买入冻结即时扣减，cash 即可用
              'holdings': holdings, 'marketValue': _r2(_mv(port, mkt)),
              'total': _r2(total), 'ret': round((total / START_CASH - 1) * 10000) / 100,
              'realized': _r2(port['realized']), 'fees': _r2(port['fees']),
              'trades': port['trades'][-40:][::-1],
              'dayAssets': port['day_assets'][-60:],
              'favorites': port['favorites'],
              'np': nameplate_of(data, pid)}
        for o in root_orders(data).values():
            if o['uid'] == pid:
                orders_all.append({'oid': o['oid'], 'sid': o['sid'], 'name': o['name'],
                                   'side': o['side'], 'price': o['price'], 'qty': o['qty'],
                                   'filled': o['filled'], 'status': o['status'],
                                   'ts': o['ts'], 'day': o['day']})
        orders_all.sort(key=lambda x: -x['ts'])
    acc = data['stocks2'].get('dragon_acc', {})
    rows = sorted(({'name': pass_display(data, uid), 'amount': _r2(a)} for uid, a in acc.items()),
                  key=lambda r: -r['amount'])[:5]
    sector_heat = sorted(({'name': SECTORS[k]['name'],
                           'avg': round(sum(x['chg'] for x in market
                                            if x['sector'] == SECTORS[k]['name'] and not x['halted'])
                                        / max(1, sum(1 for x in market
                                                     if x['sector'] == SECTORS[k]['name'] and not x['halted'])), 2)}
                          for k in SECTORS), key=lambda x: -x['avg'])
    return {'day': mkt['day'], 'tick': mkt['tick'],
            'phase': 'opencall' if mkt['tick'] == 0 else 'open',
            'index': round(3000 * math.exp(mkt['mlog']), 2), 'indexChg': idx_chg,
            'up': up, 'down': dn, 'flat': len(market) - up - dn,
            'market': market, 'sel': sel, 'me': me,
            'myOrders': [o for o in orders_all if o['day'] == mkt['day'] and o['status'] in ('已报', '部成')],
            'myOrdersAll': orders_all[:60],
            'sectorHeat': sector_heat, 'dragon': {'day': mkt['day'], 'rows': rows},
            'announcements': mkt['ann'][:12],
            'startCash': START_CASH, 'bucketSecs': BUCKET_SECS,
            'feeRate': FEE_RATE, 'feeMin': FEE_MIN, 'stamp': STAMP_TAX,
            'unit': UNIT, 'priceLimit': PRICE_LIMIT,
            'serverNow': int(time.time() * 1000)}


def root_orders(data):
    return data['stocks2'].setdefault('orders', {})


# 旧账户可能缺「后来才加」的字段（自选 favorites / 日榜 day_assets / 佣金累计 fees、
# 冻结现金 frozen_cash…），撤单/迁移/视图都是直接下标读。值是可变类型时给**工厂**
# （每次补默认值新建一份，绝不共享同一容器）。
_PORT_DEFAULTS = (('frozen_cash', 0.0), ('positions', dict), ('realized', 0.0),
                  ('fees', 0.0), ('trades', list), ('favorites', list),
                  ('day_assets', list))


def _port(root, pid):
    """取（必要时建）pid 的账户。载入兼容契约：已存在的旧账户缺新字段时按新骨架
    setdefault 补齐（只补缺、不覆盖），保证 _migrate_order_fees 的 port['trades']、
    stocks_view 的 port['favorites']/port['day_assets'] 等直接下标不 KeyError。"""
    ports = root.setdefault('ports', {})
    port = ports.get(pid)
    if not port:
        port = {'cash': float(START_CASH), 'frozen_cash': 0.0, 'positions': {},
                'realized': 0.0, 'fees': 0.0, 'trades': [], 'favorites': [],
                'day_assets': [], 'created': time.time()}
        ports[pid] = port
        return port
    for k, v in _PORT_DEFAULTS:
        if k not in port:
            port[k] = v() if callable(v) else v
    return port


def _positions_snapshot(mkt):
    return {sid: st['last'] for sid, st in mkt['stocks'].items()}


# ── 路由 ────────────────────────────────────────────────────────────────
def _fail(h, msg, code=400):
    h._json({'ok': False, 'error': msg}, code)


def _authed(data, payload):
    """验签 + 注册校验（R1 口径：交易/转账只认注册玩家）。返回 pid 或 None。"""
    pid = pass_id(payload)
    if not pid or not registered_pass(data, pid):
        return None
    return pid


def stocks_state(h):
    """GET /api/stocks/state?pass=&sig=&sid=：行情懒推进 + 快照 + 我的账户。"""
    from urllib.parse import parse_qs, urlparse
    qs = parse_qs(urlparse(h.path).query)
    pid = pass_id({'pass': qs.get('pass', [''])[0], 'sig': qs.get('sig', [''])[0]})
    sel_sid = str(qs.get('sid', ['ALHS'])[0])
    if sel_sid not in STOCK_BY_ID:
        sel_sid = STOCK_DEFS[0]['sid']
    with LOCK:
        data = load_state()
        old_market = data.get('stocks2', {}).get('market')
        mkt = _market(data)
        root = data['stocks2']
        changed = _migrate_order_fees(root) or mkt is not old_market
        trade_vol = root.get('trade_vol', {}) or {}
        target = int(time.time() // BUCKET_SECS)
        advanced = _advance(mkt, target, trade_vol, root)
        root['trade_vol'] = {}
        if pid:
            new_port = not root.get('ports', {}).get(pid)
            port = _port(root, pid)
            old_rec = dict(data.get('passes', {}).get(pid) or {})
            old_peak = (old_rec.get('st') or {}).get('sk2_peak')
            rec = pass_record(data, pid)
            st_max(rec, 'sk2_peak', int(_total(port, mkt, root_orders(data), pid)))
            changed = changed or new_port or old_rec != rec or old_peak != rec['st']['sk2_peak']
        if advanced or changed or trade_vol:
            save_state(data)   # 初始化/开户/纪录变更也落盘，同 bucket 无变化轮询不写盘
        h._json({'ok': True, 'uid': pid or None,
                 'state': stocks_view(data, pid, sel_sid)})
    return


def stocks_order(h, payload):
    """限价委托：校验（涨跌停/整手/停牌/在途上限）→ 冻结 → 入簿 → 立即试撮。"""
    pid = pass_id(payload)
    with LOCK:
        data = load_state()
        if not pid or not registered_pass(data, pid):
            return _fail(h, '注册后才能交易，注册后会自动回到这里', 403)
        mkt = _market(data)
        _migrate_order_fees(data['stocks2'])
        _advance(mkt, int(time.time() // BUCKET_SECS), data['stocks2'].get('trade_vol', {}) or {}, data['stocks2'])
        sid = str(payload.get('sid', ''))
        d = STOCK_BY_ID.get(sid)
        if not d:
            return _fail(h, '没有这只股票')
        st = mkt['stocks'][sid]
        if st['halted']:
            return _fail(h, '%s 停牌中，暂停交易' % d['name'])
        side = str(payload.get('side', ''))
        if side not in ('buy', 'sell'):
            return _fail(h, 'side 得是 buy 或 sell')
        try:
            price = _r2(float(payload.get('price')))
            qty = int(payload.get('qty'))
        except (TypeError, ValueError):
            return _fail(h, '价格/数量格式不对')
        q = _quote(mkt, sid)
        if price <= 0:
            return _fail(h, '限价必须大于 0')
        if price > q['up'] or price < q['dn']:
            return _fail(h, '委托价超出涨跌停区间 [%.2f, %.2f]，成为废单' % (q['dn'], q['up']))
        if qty <= 0 or qty % UNIT != 0:
            return _fail(h, '委托数量须为 %d 股的整数倍' % UNIT)
        if qty > MAX_ORDER_QTY:
            return _fail(h, '单笔委托上限 %d 股' % MAX_ORDER_QTY)
        port = _port(data['stocks2'], pid)
        if sum(1 for o in root_orders(data).values()
               if o['uid'] == pid and o['status'] in ('已报', '部成')) >= MAX_OPEN_ORDERS:
            return _fail(h, '未成交委托过多，先撤几笔')
        if side == 'sell':
            pos = port['positions'].get(sid)
            avail = pos['avail'] if pos else 0
            if avail < qty:
                return _fail(h, '可卖数量不足（T+1：今日买入明日才可卖，可卖 %d）' % avail)
        fee_reserve = _commission(price * qty)
        frozen = _r2(price * qty + fee_reserve) if side == 'buy' else 0.0
        if side == 'buy' and port['cash'] < frozen:
            return _fail(h, '可用资金不足：需 %.2f（含佣金），可用 %.2f' % (frozen, port['cash']))
        oid = 'O%d%04d' % (int(time.time() * 1000) % 10 ** 10,
                           len(root_orders(data)) % 10000)
        order = {'oid': oid, 'uid': pid, 'sid': sid, 'name': d['name'], 'side': side,
                 'price': price, 'qty': qty, 'filled': 0, 'status': '已报',
                 'filled_amount': 0.0, 'commission_paid': 0.0,
                 'ts': time.time(), 'day': mkt['day'], 'frozen': frozen,
                 'cost': (port['positions'].get(sid) or {}).get('cost', 0.0)}
        root_orders(data)[oid] = order
        _freeze(data['stocks2'], order)
        _fill_immediate(mkt, data['stocks2'], order, _quote(mkt, sid))
        save_state(data)
        h._json({'ok': True, 'oid': oid, 'status': order['status'],
                 'filled': order['filled'],
                 'state': stocks_view(data, pid, sid)})
    return


def _fill_immediate(mkt, sroot, order, q):
    """新委托立即与做市商档撮合一次（簿内对手单由后续 bucket 统一撮合）。"""
    rem = order['qty'] - order['filled']
    levels = q['asks'] if order['side'] == 'buy' else q['bids']
    trade_vol = sroot.setdefault('trade_vol', {})
    for lv in levels:
        if rem <= 0:
            break
        if order['side'] == 'buy' and order['price'] < lv['price']:
            break
        if order['side'] == 'sell' and order['price'] > lv['price']:
            break
        chunk = min(rem, lv['qty'])
        if chunk > 0:
            _exec(mkt, sroot, sroot.setdefault('orders', {}), order, lv['price'], chunk, q, trade_vol)
            lv['qty'] -= chunk
            rem -= chunk


def stocks_cancel(h, payload):
    pid = pass_id(payload)
    with LOCK:
        data = load_state()
        if not pid or not registered_pass(data, pid):
            return _fail(h, '注册后才能交易，注册后会自动回到这里', 403)
        mkt = _market(data)
        oid = str(payload.get('oid', ''))
        orders = root_orders(data)
        o = orders.get(oid)
        was_open = o and o['status'] in ('已报', '部成')
        _migrate_order_fees(data['stocks2'])
        migrated_cancel = was_open and o['status'] == '已撤'
        _advance(mkt, int(time.time() // BUCKET_SECS), data['stocks2'].get('trade_vol', {}) or {}, data['stocks2'])
        if not o or o['uid'] != pid:
            return _fail(h, '委托不存在', 404)
        if o['status'] in ('已报', '部成'):
            rem = o['qty'] - o['filled']
            _unfreeze(data['stocks2'], o, rem)      # FIX-3：只退冻结剩余（精确，无多退）
            o['status'] = '已撤'
        elif not migrated_cancel:
            return _fail(h, '委托状态「%s」不可撤' % o['status'])
        save_state(data)
        h._json({'ok': True, 'state': stocks_view(data, pid, o['sid'])})
    return


def stocks_fav(h, payload):
    pid = pass_id(payload)
    with LOCK:
        data = load_state()
        if not pid or not registered_pass(data, pid):
            return _fail(h, '注册后才能使用自选股，注册后会自动回到这里', 403)
        _market(data)
        sid = str(payload.get('sid', ''))
        if sid not in STOCK_BY_ID:
            return _fail(h, '没有这只股票')
        port = _port(data['stocks2'], pid)
        if sid in port['favorites']:
            port['favorites'].remove(sid)
        else:
            port['favorites'].append(sid)
        save_state(data)
        h._json({'ok': True, 'favorites': port['favorites']})
    return


def stocks_tier(wins):
    for th, nm in ((20, '股神附体'), (10, '长线赢家'), (4, '日内交易员'), (1, '初入市场'), (0, '持币观望')):
        if wins >= th:
            return nm
    return '持币观望'


_routes = {'order': stocks_order, 'cancel': stocks_cancel,
       'favorite': stocks_fav}

# import 即自注册（app.py 零编辑；单进程同端口，无独立子系统）
register('stocks2', routes=_routes, state_fn=stocks_state, tier_fn=stocks_tier)
