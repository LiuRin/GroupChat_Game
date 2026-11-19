# -*- coding: utf-8 -*-
"""gq.games.stocks -- 游戏股（2026-11-14 游戏股批，整体重写原模拟炒股）

改这里之前先读设计拍板（2026-11-13/14 用户逐条拍板 + 红队子 agent 评审 + 
tools/stock_sim.py 48 配置全网格 PASS 验证，记录见 PROJECT-BRIEF / ISSUES 经济批）：

  - **积分直连**：买卖/做空保证金直接走站内积分（pass pts），不再有独立模拟点。
    旧模拟盘（30s 教学盘）在首次触碰时全员清零留档到 `_backup/stocks-legacy-*.json`。
  - **股价 = 真实游玩热度驱动**：信号 = 每小时去重真实玩家数（COUNT(DISTINCT pid)，
    pid≠'' 且 result 非 void——AI 补位/故障局不入信号，红队 P0-3）− 14 天同时段
    EMA 基线（绝对差非比例，防夜猫子小样本把 H 打满），H = tanh(Δ/κ)。
  - **三通道公式**：r = λ·(anchor/p−1) + α·max(H,0) + (v0+β·max(H,0))·g，clamp ±CAP。
    漂移只取 max(H,0)：没人玩=没消息=横盘，不出现「长假集体阴跌」（红队 P1-6 场景三）。
    anchor 溢价只向上：冷门股锚=面值，退热回落不击穿（锚击穿=全市场阴跌，sim 实测复现过）。
  - **随机股**：小凛重工/绊倒猫 kind=random，H≡0 + 零漂移 + 锚回归——修掉旧引擎
    drift>0「只会涨」的病（旧参数 30s 桶复利日漂移 +20%~180%，注释自称 3~5% 差 20 倍）。
  - **盈利走全站收益曲线**：卖出/平空的正盈利过 curve_award（与所有铸分口同一条
    曲线，红队 P2-15 前置「股市盈亏过 curve」）；亏损/佣金不进曲线；本金返还不过曲线。
  - **做空 = 全额保证金**：开空冻结等额积分记 p0，跌多少赚多少（盈利部分过曲线），
    涨到 2×p0 惰性爆仓本金归零（保证金没收=回收），无追债无强平线程。
  - **池子 = data/stocks.json 白名单**（红队 P2-13 修法：不搞 registry 自动并入，
    测试辅助模块误注册也不会上市；新游戏上市 = 配置加一行，gate=true 的条目还要等
    registry 出现该 id——肉鸽牌局合进 main 前不会开盘）。从配置删掉一只股 = 按
    最后收盘价摘牌清算（多头按价结算、空头按价平回，红队 P1-10，不许持仓冻死）。
  - **tick = 1 小时**（用户拍板「一天 24 次变动」；30s 教学盘退役）。惰性推进零线程，
    与 hb_tick/lianli_tick 同一套「轮询即推进」约定；价格因子 blake2b(seed, hour)
    确定性——同一 checkpoint 重放得同一序列，进程重启不改价。
  - 基线种子 = 1.0（红队 P2-11：上线首日有一次性的 launch pump 残留，学习卡注明）。
  - **GQ_PLAYLOG 隔离是市场完整性红线**：测试不隔离日志库 = 测试特征行混进生产
    plays.db = 市场信号被污染（2026-11-13 有前科）。信号查询一律走
    gq.playlog.plays_hourly_pids（GQ_PLAYLOG 环境变量生效）。
  - 模拟验证：`python tools/stock_sim.py`（真实 plays.db 回放 + 攻击组合 + 参数扫描）；
    改信号口径或引擎参数后必须复跑。数值 ⚖ 都在 data/stocks.json。

路由（注册表兜底分发，app.py 零编辑）：
  GET  /api/stocks/state?pass=&sig=   行情 + 我的组合 + 排行榜（匿名可看盘）
  POST /api/stocks/trade              side = buy / sell / short / cover
"""
import hashlib
import json
import math
import os
import time
import traceback
from urllib.parse import parse_qs, urlparse

from gq.auth import pass_id
from gq.economy import record as economy_record
from gq.playlog import (log_play, plays_hourly_event, plays_hourly_pid_rows,
                        plays_hourly_pids, plays_recent_pairs)
from gq.points import (add_report, check_ach, curve_award, honor_of, nameplate_of,
                       pass_display, pass_record, st_inc, st_max)
from gq.registry import GAMES, register
from gq.store import LOCK, ROOT, load_state, registered_pass, save_state

# ---------- 配置（data/stocks.json 白名单 + 引擎参数，缺文件回退默认） ----------
_ENGINE_DEFAULT = {"lam": 0.02, "alpha": 0.02, "beta": 0.03, "v0": 0.02, "kappa": 2.0,
                   "zeta": 1.0, "cap": 0.08, "floor": 0.5, "face": 10.0,
                   "feeRate": 0.001, "feeMin": 1, "bucketSecs": 3600, "histKeep": 240,
                   "basisDays": 14, "soloA": 0.3, "soloB": 0.5, "soloV0": 0.7,
                   # 多信号合成（2026-11-14 批：热度/饱和局数/役满事件 → 单标量 H）
                   "kappaR": 3.0,          # 强度通道刻度（饱和局数数量纲）
                   "wInt": 0.6,            # 强度通道权重
                   "wEvt": 3.0,            # 事件通道权重（役满脉冲，不进任何 EMA）
                   "satW": [1.0, 0.5, 0.25]}  # 每人第 1/2/3 局的饱和权重，第 4 局起 0——刷局上限 1.75 人当量


def _load_cfg():
    cfg = {"engine": dict(_ENGINE_DEFAULT), "stocks": []}
    try:
        with open(os.path.join(ROOT, "data", "stocks.json"), encoding="utf-8") as f:
            raw = json.load(f)
        eng = dict(_ENGINE_DEFAULT)
        eng.update(raw.get("engine") or {})
        cfg["engine"] = eng
        cfg["stocks"] = [s for s in (raw.get("stocks") or []) if isinstance(s, dict) and s.get("id")]
    except Exception:
        traceback.print_exc()
    return cfg


CFG = _load_cfg()
E = CFG["engine"].get            # E("lam") 等引擎参数取值
BUCKET = int(E("bucketSecs"))    # 3600：一小时一收盘（惰性推进零线程）
MAX_IDLE_BUCKETS = 24 * 90       # 闲置超 90 天硬重同步（防开机巨卡，同旧引擎约定）


def _live():
    """生效池子：白名单 − gate 未满足（registry 里还没有这个游戏）。"""
    return [s for s in CFG["stocks"] if not (s.get("gate") and s["id"] not in GAMES)]


def _name(sid):
    for s in _live():
        if s["id"] == sid:
            return s.get("name") or sid
    return sid


def _fee(x):
    return round(max(E("feeMin"), x * E("feeRate")), 2)


def _gauss(seed, k):
    """确定性标准正态：(seed, hour_bucket) → N(0,1)。blake2b 摘要 → Box-Muller。"""
    h = hashlib.blake2b(("%s|%d" % (seed, k)).encode(), digest_size=8).digest()
    u1 = (int.from_bytes(h[:4], "big") + 1) / 4294967297.0
    u2 = int.from_bytes(h[4:], "big") / 4294967296.0
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


def _today():
    return time.strftime("%Y-%m-%d")


def _hour_str(k):
    """bucket k（epoch 小时）→ plays.ts 的文本口径（playlog 写入用本地时间）。"""
    return time.strftime("%Y-%m-%d %H:00:00", time.localtime(k * 3600))


def _ts_str(secs):
    """epoch 秒 → plays.ts 的文本口径（与 log_play 同格式，精确到秒、本地时间）。"""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(secs))


def _safe(fn):
    """单游戏异常隔离（与 lianli 同约定）：任何异常回 500 JSON，不拖垮服务。"""
    def wrap(*args):
        try:
            return fn(*args)
        except Exception:
            traceback.print_exc()
            try:
                args[0]._json({"error": "游戏股开小差了，请稍后再试"}, 500)
            except Exception:
                pass
    return wrap


# ---------- 迁移（旧模拟盘清零留档） ----------
def _migrate_legacy(data, root):
    """旧 30s 教学盘 → _backup/ 留档后清零（AGENTS.md：备份一律写 _backup/ 带日期原因）。"""
    try:
        bdir = os.path.join(ROOT, "_backup")
        os.makedirs(bdir, exist_ok=True)
        path = os.path.join(bdir, "stocks-legacy-%s.json" % time.strftime("%Y%m%d-%H%M%S"))
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"market": root.get("market"), "ports": root.get("ports"),
                       "note": "2026-11-14 游戏股批：模拟盘退役清零留档"}, f, ensure_ascii=False, indent=1)
        add_report(data, "模拟炒股退役：旧模拟盘清零留档，游戏股改用站内积分直接交易")
    except Exception:
        traceback.print_exc()
    root.pop("market", None)
    root.pop("ports", None)


def _is_legacy(root):
    """旧盘特征：market 条目没有 bema（新条目必有）/ ports 里还有模拟点 cash。"""
    for m in (root.get("market") or {}).values():
        if not isinstance(m, dict) or "bema" not in m:
            return True
    for p in (root.get("ports") or {}).values():
        if isinstance(p, dict) and "cash" in p:
            return True
    return False


# ---------- 市场状态（调用方必须持 LOCK） ----------
def _heal_entry(m):
    """逐条自愈（同 gq.store.normalize 惯例）：老格式条目补齐后加字段。
    多信号批给条目加了 rema/evt/evtName——上一代条目（有 bema 无 rema）不算
    legacy、不走迁移，漏自愈就是 KeyError: 'rema'（2026-11-14 线上实测踩过）。"""
    m.setdefault("rema", [1.0] * 24)
    m.setdefault("evt", 0)
    m.setdefault("evtName", "")
    m.setdefault("act", 0)
    m.setdefault("base", 1.0)
    m.setdefault("hist", [m.get("price", E("face"))])
    m.setdefault("hema", 0.0)
    m.setdefault("anchor", m.get("price", E("face")))
    m.setdefault("open", m.get("price", E("face")))


def stocks_market(data):
    """取（必要时初始化）data["stocks"]["market"] 活引用。返回 (mkt, created)，
    created=True 表示本次才建市场/迁移过，调用方必须落盘。"""
    root = data.setdefault("stocks", {})
    if not isinstance(root, dict):
        root = data["stocks"] = {}
    if (root.get("market") or root.get("ports")) and _is_legacy(root):
        _migrate_legacy(data, root)
    mkt = root.setdefault("market", {})
    for m in mkt.values():
        if isinstance(m, dict):
            _heal_entry(m)
    return mkt, not mkt


def _new_entry(now_b):
    """面值 IPO：基线种子 1.0（红队 P2-11，首日 launch pump 残留见学习卡）。
    bema=热度基线 / rema=饱和局数基线 / hema=长期人气（事件绝不进这三条 EMA）。"""
    return {"price": E("face"), "bucket": now_b, "day": _today(), "open": E("face"),
            "hist": [E("face")], "bema": [1.0] * 24, "rema": [1.0] * 24,
            "hema": 0.0, "anchor": E("face"), "act": 0, "base": 1.0, "evt": 0, "evtName": ""}


# ---------- 单小时推进 ----------
def _wipe_shorts(data, sid, price):
    """惰性强平：涨破 2×开仓价 → 保证金没收（回收），仓位清掉。红队 P1-10 口径。"""
    ports = data["stocks"].get("ports") or {}
    for pid, port in ports.items():
        sh = (port.get("shorts") or {}).get(sid)
        if sh and price >= 2 * sh["p0"]:
            port.get("shorts", {}).pop(sid, None)
            economy_record(data, 'stocks', Released=sh['m'], Recovered=sh['m'])
            add_report(data, "%s 的「%s」空单被强平：涨破开仓价 2 倍，保证金归零" % (pass_display(data, pid), _name(sid)))


def _sat_count(pid_rows, sat_w):
    """饱和局数：每人第 1/2/3 局按 satW **累计**计权（1 → 1.5 → 1.75），第 4 局起 0——
    单人挂机上限 1.75 人当量（红队 P0-1 的封顶线：裸局数绝不进信号，强度必须 per-pid 饱和）。"""
    cum, total = [], 0.0
    for w in sat_w:
        total += w
        cum.append(round(total, 3))
    return round(sum(cum[min(n, len(cum)) - 1] for n in pid_rows.values()), 3)


def _step(data, mkt, sid, s, k):
    """把 sid 推进到小时 k（三通道合成 H：热度/饱和局数/役满事件）。

    纪律（2026-11-14 多信号批）：
      - bema/rema/hema 三条 EMA 只吃比率类信号；**役满事件是一次性新闻，
        绝不进任何 EMA**（否则一次役满永久抬高门槛）
      - 强度通道必须 per-pid 饱和（_sat_count），裸局数=挂机免费印 α（红队 P0-1）
      - 事件通道每游戏每小时 ≤1 次，量级受 clamp ±CAP 天然封顶
    返回本小时收益 r。"""
    m = mkt[sid]
    slot = k % 24
    random_kind = s.get("kind") == "random"
    S = R = 0.0
    e = 0
    if not random_kind:
        ts0, ts1 = _hour_str(k), _hour_str(k + 1)
        ids = s.get("signal_ids") or [sid]
        try:
            S = plays_hourly_pids(ids, ts0, ts1)
            pid_rows = plays_hourly_pid_rows(ids, ts0, ts1)
            R = _sat_count(pid_rows, list(E("satW")))
            m["evtName"] = ""
            if s.get("eventLike"):
                e, ev_name = plays_hourly_event(ids, ts0, ts1, s["eventLike"])
                m["evt"], m["evtName"] = e, (ev_name if e else "")
        except Exception:
            S, R, e = 0, 0.0, 0
        m["bema"][slot] += (S - m["bema"][slot]) / max(1.0, E("basisDays"))
        m["rema"][slot] += (R - m["rema"][slot]) / max(1.0, E("basisDays"))
        m["act"], m["base"] = S, round(m["bema"][slot], 3)
        h_b = math.tanh((S - m["bema"][slot]) / max(0.1, E("kappa")))
        h_i = math.tanh((R - m["rema"][slot]) / max(0.1, E("kappaR")))
        H = math.tanh(h_b + E("wInt") * h_i + E("wEvt") * e)
        if e:
            add_report(data, "%s 打出役满，「%s」异动（新闻不进基线，下小时自动回落）"
                       % (m.get("evtName") or "群友", _name(sid)))
    else:
        H = 0.0
    # 长期人气 EMA：速率与 λ 同阶（溢价建立/消退对称，红队 P1-6 修法②）
    m["hema"] += (H - m["hema"]) * min(E("lam"), 0.05)
    if random_kind:
        m["anchor"] = E("face")
    else:
        # 锚溢价只向上：冷门股锚=面值，退热回落不击穿（锚击穿=全市场阴跌，sim 实测过）
        target = max(E("face"), min(3 * E("face"), E("face") * (1 + E("zeta") * max(m["hema"], 0.0))))
        m["anchor"] += E("lam") * (target - m["anchor"])
    solo = bool(s.get("solo"))
    a = 0.0 if random_kind else E("alpha") * (E("soloA") if solo else 1.0)
    b = 0.0 if random_kind else E("beta") * (E("soloB") if solo else 1.0)
    v0 = float(s.get("v0") or E("v0"))
    if solo and not random_kind:
        v0 *= E("soloV0")
    Hp = max(H, 0.0)   # 漂移只取正异常：没人玩=没消息=横盘（红队场景三修法）
    r = E("lam") * (m["anchor"] / m["price"] - 1) + a * Hp + (v0 + b * Hp) * _gauss(sid, k)
    r = max(-E("cap"), min(E("cap"), r))
    m["price"] = round(max(E("floor"), m["price"] * (1.0 + r)), 3)
    m["hist"].append(m["price"])
    del m["hist"][:-int(E("histKeep"))]
    if m.get("day") != _today():
        m["day"] = _today()
        m["open"] = m["price"]
    _wipe_shorts(data, sid, m["price"])
    return r


def stocks_tick(data):
    """把市场推进到**上一个已走完的小时**。返回 True = 有变化（调用方据此落盘）。

    收盘口径（2026-11-19 修，线上 bug：财报「近1小时活跃」恒为 0）：
      原来把「当前正在走的小时」当已收盘小时结算——推进发生在整点刚开始，
      库里还没有这一小时的行，于是 S 恒为 0，价格收不到热度、act 永远是 0，
      而且这一小时里再有人玩也不会重算（bucket 已到 now_b）。
      现在只结算 k ≤ now_b-1 的完整小时：小时 H 的活跃在 H 走完后才进信号，
      与文档「每小时收盘一次」一致；当前小时的实时人数由 stocks_view 现算。
    """
    mkt, created = stocks_market(data)
    now_b = int(time.time() // BUCKET)
    closed = now_b - 1        # 只结算**已走完**的小时（2026-11-19 修，见函数头注）
    changed = created
    live = {s["id"]: s for s in _live()}
    # 摘牌清算：从配置移除的股按最后收盘价结清所有持仓/空单（红队 P1-10）
    for sid in [sid for sid in mkt if sid not in live]:
        price = mkt[sid]["price"]
        for pid, port in (data["stocks"].get("ports") or {}).items():
            n = (port.get("shares") or {}).pop(sid, None) or 0
            sh = (port.get("shorts") or {}).pop(sid, None)
            if not n and not sh:
                continue
            rec = pass_record(data, pid)
            if n:
                _settle_long(data, port, rec, price, n, 0.0, sid_basis=port.get("cost", {}).pop(sid, price))
            if sh:
                _settle_short(data, port, rec, sh, sh["n"], price, 0.0)
        mkt.pop(sid, None)
        add_report(data, "「%s」摘牌：按最后收盘价 %.2f 自动清算全部持仓" % (_name(sid), price))
        changed = True
    had = bool(mkt)
    for sid, s in live.items():
        m = mkt.get(sid)
        if m is None:
            m = mkt[sid] = _new_entry(closed)
            changed = True
            if had:   # 市场已在跑时的首发 = IPO 播报；首次建市不播（一次十几条太吵）
                add_report(data, "新游戏上市：「%s」发行价 %.0f 积分（游玩热度即基本面）" % (s.get("name") or sid, E("face")))
        b = m.get("bucket", closed)
        if b >= closed:
            continue
        if closed - b > MAX_IDLE_BUCKETS:
            m["bucket"] = closed
            m["hist"] = [m["price"]]
            changed = True
            continue
        for k in range(b + 1, closed + 1):
            _step(data, mkt, sid, s, k)
        m["bucket"] = closed
        changed = True
    return changed


# ---------- 组合（调用方必须持 LOCK） ----------
def stocks_port(data, pid):
    ports = data["stocks"].setdefault("ports", {})
    port = ports.get(pid)
    if not port:
        port = {"shares": {}, "cost": {}, "shorts": {}, "realized": 0.0,
                "invested": 0.0, "trades": 0, "created": time.time()}
        ports[pid] = port
    if "invested" not in port:
        # 老账户补种：invested = 累计投入本金（买入含佣金的成本累计 + 开空保证金）。
        # 已有仓位按当前成本口径补记，之后增量累计——收益率分母从这里来。
        port["invested"] = round(sum(port.get("cost", {}).get(s, 0.0) * n
                                     for s, n in port.get("shares", {}).items())
                                 + sum(sh.get("m", 0.0) for sh in port.get("shorts", {}).values()), 2)
    return port


def _settle_long(data, port, rec, price, n, fee, sid_basis):
    """按 price 结算 n 股多头：本金返还不过曲线，正盈利过全站收益曲线（红队 P2-15）。"""
    basis = round(sid_basis * n, 2)
    proceeds = round(n * price - fee, 2)
    pnl = round(proceeds - basis, 2)
    give = curve_award(rec, pnl) if pnl > 0 else pnl
    rec["pts"] = round(rec.get("pts", 0) + basis + give, 2)
    economy_record(data, 'stocks', Released=basis, Issued=max(give, 0), Recovered=max(-give, 0))
    port["realized"] = round(port.get("realized", 0) + pnl, 2)
    return pnl


def _settle_short(data, port, rec, sh, n_c, price, fee):
    """平 n_c 股空头：保证金按比例退，正盈利过曲线；payout 钳 ≥0（无追债）。

    只改 rec/port/ sh 本体，不动 port["shorts"] 的键——删键由调用方按 sid 处理。
    """
    n_c = min(n_c, sh["n"])
    m_c = round(sh["m"] * (n_c / sh["n"]), 2) if sh["n"] else 0.0
    pnl = round(n_c * (sh["p0"] - price) - fee, 2)
    payout = (m_c + curve_award(rec, pnl)) if pnl > 0 else max(0.0, m_c + pnl)
    rec["pts"] = round(rec.get("pts", 0) + payout, 2)
    economy_record(data, 'stocks', Released=m_c, Issued=max(0, payout - m_c),
                   Recovered=max(0, m_c - payout))
    sh["n"] = round(sh["n"] - n_c, 6)
    sh["m"] = round(sh["m"] - m_c, 2)
    port["realized"] = round(port.get("realized", 0) + pnl, 2)
    return pnl


def _live_act():
    """「近1小时活跃」实时口径：滚动 60 分钟内去重真实玩家数，按股聚合。

    与收盘信号（_step 的 S）分工：S 只认**已走完**的小时（价格用），这里现算
    「现在这一小时有多少人在玩」（财报展示用）。一次查询覆盖全部游戏，行数
    是一小时内 玩家×游戏 的对数，量级很小；同一人玩多只股各自算一次（与
    plays_hourly_pids 的按股 DISTINCT 口径一致）。
    """
    stocks = _live()
    ids = [g for s in stocks for g in (s.get("signal_ids") or [s["id"]])]
    now = int(time.time())
    pairs = plays_recent_pairs(ids, _ts_str(now - BUCKET), _ts_str(now))
    if not pairs:
        return {}
    out = {}
    for s in stocks:
        mine = set(s.get("signal_ids") or [s["id"]])
        out[s["id"]] = len({pid for game, pid in pairs if game in mine})
    return out


def stocks_view(data, pid):
    """行情/组合/排行榜出站视图。调用方必须持 LOCK。"""
    mkt, _ = stocks_market(data)
    act_live = _live_act()
    market = []
    for s in _live():
        m = mkt.get(s["id"])
        if not m:
            continue
        market.append({"id": s["id"], "name": s.get("name") or s["id"],
                       "price": m["price"], "open": m.get("open", m["price"]),
                       "chg": round((m["price"] / m["open"] - 1) * 100, 2) if m.get("open") else 0.0,
                       "hist": m.get("hist", []),
                       "act": act_live.get(s["id"], 0),
                       "actClosed": m.get("act", 0),
                       "base": m.get("base", 1.0),
                       "evt": m.get("evt", 0), "evtName": m.get("evtName", ""),
                       "random": s.get("kind") == "random", "solo": bool(s.get("solo"))})
    me = None
    if pid and registered_pass(data, pid):
        port = (data["stocks"].get("ports") or {}).get(pid)
        if port:
            rec = pass_record(data, pid)
            holdings = [{"id": sid, "name": _name(sid), "shares": n,
                         "cost": port.get("cost", {}).get(sid, 0.0), "price": mkt[sid]["price"],
                         "mv": round(mkt[sid]["price"] * n, 2),
                         "pl": round((mkt[sid]["price"] - port.get("cost", {}).get(sid, 0.0)) * n, 2)}
                        for sid, n in sorted(port.get("shares", {}).items()) if sid in mkt]
            shorts = [{"id": sid, "name": _name(sid), "n": sh["n"], "p0": sh["p0"],
                       "price": mkt[sid]["price"], "margin": sh["m"],
                       "pl": round((sh["p0"] - mkt[sid]["price"]) * sh["n"], 2)}
                      for sid, sh in sorted(port.get("shorts", {}).items()) if sid in mkt]
            total = round(rec.get("pts", 0)
                          + sum(hd["mv"] for hd in holdings)
                          + sum(sd["margin"] for sd in shorts), 2)
            st_max(rec, "sk_peak", int(total))
            me = {"pts": round(rec.get("pts", 0), 2), "holdings": holdings, "shorts": shorts,
                  "total": total, "realized": round(port.get("realized", 0.0), 2),
                  "trades": port.get("trades", 0), "np": nameplate_of(data, pid),
                  "h": honor_of(data, pid)}
    # 排行榜 = 股市净盈亏（2026-11-14 用户拍板：与积分余额脱钩——其他渠道加减分
    # 不污染股市榜）。净盈亏 = 已实现 + 浮动盈亏；百分比 = 净盈亏 / 累计投入本金。
    rows = []
    for p, port in (data["stocks"].get("ports") or {}).items():
        unh = sum((mkt[sid]["price"] - port.get("cost", {}).get(sid, 0.0)) * n
                  for sid, n in port.get("shares", {}).items() if sid in mkt) \
            + sum((sh["p0"] - mkt[sid]["price"]) * sh["n"]
                  for sid, sh in port.get("shorts", {}).items() if sid in mkt)
        net = round(port.get("realized", 0.0) + unh, 2)
        invested = port.get("invested", 0.0)
        rows.append({"pid": p, "name": pass_display(data, p), "net": net,
                     "pct": round(net / invested * 100, 2) if invested > 0 else None})
    rows.sort(key=lambda r: -r["net"])
    # 2026-11-19 用户要求加亏爆榜：赚/亏两榜按符号对称——赚爆榜只收净盈利 >0
    # （亏钱的人挂"赚爆榜"名不副实），亏爆榜只收净亏 <0 且最亏在前；
    # 百分比同为净盈亏/累计投入本金。
    top = [{"name": r["name"], "np": nameplate_of(data, r["pid"]),
            "h": honor_of(data, r["pid"]),
            "net": r["net"], "pct": r["pct"]}
           for r in (r for r in rows if r["net"] > 0)][:10]
    # 亏爆榜（2026-11-19 用户要求）：只收净盈亏 < 0 的账户，最亏在前（净盈亏升序）；
    # 不拿「盈利最少」凑数——没有真亏的人就是空榜，这样榜才不误导。
    flop = [{"name": r["name"], "np": nameplate_of(data, r["pid"]),
             "h": honor_of(data, r["pid"]),
             "net": r["net"], "pct": r["pct"]}
            for r in sorted((r for r in rows if r["net"] < 0),
                            key=lambda r: r["net"])[:10]]
    return {"market": market, "me": me, "top": top, "flop": flop,
            "feeRate": E("feeRate"), "feeMin": E("feeMin"),
            "bucketSecs": BUCKET, "face": E("face"), "cap": E("cap"),
            "serverNow": int(time.time() * 1000)}


# ---------- 路由 ----------
def stocks_trade(h, payload):
    """买入/卖出/开空/平空：side=buy|sell|short|cover，n=股数（正整数）。

    积分直连：买入扣 pts、卖出返还本金+盈利（盈利过全站收益曲线）；开空冻结等额
    保证金，平空退保证金±差价，涨破 2×p0 惰性爆仓保证金归零。
    """
    pid = pass_id(payload)
    if not pid or not registered_pass(load_state(), pid):
        h._json({"error": "注册后才能交易", "needRegister": True}, 403)
        return
    sid = str(payload.get("stock", ""))
    s = next((x for x in _live() if x["id"] == sid), None)
    if s is None:
        h._json({"error": "没有这只股票"}, 400)
        return
    side = str(payload.get("side", "")).strip().lower()
    if side not in ("buy", "sell", "short", "cover"):
        h._json({"error": "side 得是 buy / sell / short / cover"}, 400)
        return
    try:
        n = int(payload.get("n"))
    except (TypeError, ValueError):
        n = 0
    if n <= 0 or n > 100000:
        h._json({"error": "股数得是 1~100000"}, 400)
        return
    with LOCK:
        data = load_state()
        stocks_tick(data)
        mkt, _ = stocks_market(data)
        m = mkt.get(sid)
        if m is None:
            h._json({"error": "这只股票还没开盘"}, 400)
            return
        price = m["price"]
        rec = pass_record(data, pid)
        port = stocks_port(data, pid)
        fee_paid = 0.0
        if side == "buy":
            fee = _fee(n * price)
            fee_paid = fee
            cost = round(n * price + fee, 2)
            if rec.get("pts", 0) < cost:
                h._json({"error": "积分不够：需 {}，现有 {}".format(cost, round(rec.get("pts", 0), 2))}, 400)
                return
            rec["pts"] = round(rec.get("pts", 0) - cost, 2)
            economy_record(data, 'stocks', Frozen=cost)
            old = port["shares"].get(sid, 0)
            avg = port["cost"].get(sid, 0.0)
            # 买入佣金摊进成本（与真实口径一致）
            port["cost"][sid] = round((avg * old + price * n + fee) / (old + n), 3)
            port["shares"][sid] = old + n
            port["invested"] = round(port.get("invested", 0.0) + cost, 2)   # 累计投入本金（收益率分母）
        elif side == "sell":
            have = port["shares"].get(sid, 0)
            if have < n:
                h._json({"error": "持股只有 {} 股，卖不了 {}".format(have, n)}, 400)
                return
            avg = port["cost"].get(sid, price)
            fee = _fee(n * price)
            fee_paid = fee
            pnl = _settle_long(data, port, rec, price, n, fee, avg)
            remain = have - n
            if remain > 0:
                port["cost"][sid] = avg          # 均价不变，只减股数
                port["shares"][sid] = remain
            else:
                port["shares"].pop(sid, None)
                port["cost"].pop(sid, None)
        elif side == "short":
            margin = round(n * price, 2)
            fee = _fee(n * price)
            if rec.get("pts", 0) < margin + fee:
                h._json({"error": "积分不够：开空需冻结 {} + 佣金 {}，现有 {}".format(
                    margin, fee, round(rec.get("pts", 0), 2))}, 400)
                return
            rec["pts"] = round(rec.get("pts", 0) - margin - fee, 2)
            economy_record(data, 'stocks', Frozen=margin, Recovered=fee)
            sh = port["shorts"].get(sid) or {"n": 0, "m": 0.0, "p0": price}
            if sh["n"] > 0:   # 加仓摊平开仓价（同做多均价口径）
                sh["p0"] = round((sh["p0"] * sh["n"] + price * n) / (sh["n"] + n), 3)
            else:
                sh["p0"] = price
            sh["n"] += n
            sh["m"] = round(sh["m"] + margin, 2)
            port["shorts"][sid] = sh
            port["invested"] = round(port.get("invested", 0.0) + margin + fee, 2)
            fee_paid = fee
        else:   # cover
            sh = port["shorts"].get(sid)
            if not sh or sh["n"] <= 0:
                h._json({"error": "没有这只股的空单"}, 400)
                return
            n_c = min(n, int(sh["n"]))
            fee = _fee(n_c * price)
            if price >= 2 * sh["p0"]:
                fee_paid = 0.0
                # 理论上 tick 已先强平；兜底同口径：保证金归零，仓位清掉，不收佣金
                port["shorts"].pop(sid, None)
                economy_record(data, 'stocks', Released=sh['m'], Recovered=sh['m'])
                add_report(data, "%s 的「%s」空单被强平：涨破开仓价 2 倍，保证金归零" % (pass_display(data, pid), _name(sid)))
            else:
                pnl = _settle_short(data, port, rec, sh, n_c, price, fee)
                fee_paid = fee
                if sh.get("n", 0) <= 1e-6:
                    port["shorts"].pop(sid, None)
        port["trades"] += 1
        total = (rec.get("pts", 0)
                 + sum(mkt[sid2]["price"] * n2 for sid2, n2 in port["shares"].items() if sid2 in mkt)
                 + sum(sh2["m"] for sid2, sh2 in port["shorts"].items() if sid2 in mkt))
        st_inc(rec, "sk_trades")
        st_max(rec, "sk_peak", int(total))
        check_ach(data, pid, rec)
        log_play("stocks", pid, pass_display(data, pid), side, n,
                 extra={"stock": sid, "price": price, "fee": fee_paid, "total": round(total, 2)})
        save_state(data)
        h._json({"state": stocks_view(data, pid)})
    return


def stocks_state(h):
    """GET /api/stocks/state：行情快照 + 我的组合 + 排行榜。顺路懒推进（有变化才落盘）。"""
    qs = parse_qs(urlparse(h.path).query)
    pid = pass_id({"pass": qs.get("pass", [""])[0], "sig": qs.get("sig", [""])[0]})
    with LOCK:
        data = load_state()
        changed = stocks_tick(data)
        peak_before = None
        if pid:
            peak_before = (((data.get("passes") or {}).get(pid) or {}).get("st") or {}).get("sk_peak")
        if pid and registered_pass(data, pid):
            port = stocks_port(data, pid)     # 查看即开户（免费，无资金划转）
            changed = changed or not port.get("opened", False)
            port["opened"] = True
        view = stocks_view(data, pid)         # view 内部会顺路刷新 sk_peak
        me = view.get("me") or {}
        if pid and me.get("total") is not None and int(me["total"]) != peak_before:
            changed = True                    # 仅峰值刷新也要落盘（P2-12 口径）
        if changed:
            save_state(data)
        h._json({"state": view})
    return


_routes = {"trade": stocks_trade}

# import 即自注册：stocks 无房间概念，不进 ROOM_GAMES；GET state 走 state_fn
register("stocks", routes=_routes, state_fn=stocks_state)
