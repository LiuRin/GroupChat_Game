# -*- coding: utf-8 -*-
"""gq.games.stocks -- 模拟炒股（模拟盘教学功能，2026-11-08）

设计拍板（先看这里再改）：
  - **虚拟点数独立记账**：每人初始 100,000 模拟点，与站内积分（pts）完全隔离，
    不可互兑——模拟盘教学定位，杜绝把站内经济 conduit 打穿。
  - **市场引擎无后台线程**：30 秒一个 tick bucket，价格由「确定性伪随机因子」演化
    （blake2b(seed,bucket) → 高斯），状态里只存 checkpoint（price/bucket/日内开盘/
    240 点历史）。有人轮询或交易时懒推进到当前 bucket 并落盘——和 hb_tick/lianli_tick
    同一套「轮询即推进」约定，写盘频率被 bucket 天然限流（≤1 次/30s/有人的房）。
  - 因子按 (seed, bucket) 哈希定死：从任意 checkpoint 重放得到同一序列，进程重启
    不改价；不同客户端拿到的同一 bucket 价格一致。
  - **交易规则照真实 A 股简化**：佣金 0.1%（最低 5 点，双边）、按当前价成交、
    整股成交；T+0 放宽（模拟盘随时可卖，方便练手）——差异在学习卡里明示。
  - 注册门禁：GET state 匿名可读（看盘/排行榜）；POST trade 只认注册通行证
    （路由内自查 pass_id + registered_pass，回 403 needRegister）——stocks 不在
    app.py 的 ROOM_GAMES/PLAY_ACTIONS 名单里，门禁在模块内自管，不改 app.py。

路由（注册表兜底分发，app.py 零编辑）：
  GET  /api/stocks/state?pass=&sig=   行情 + 我的组合 + 排行榜
  POST /api/stocks/trade              买入/卖出 {stock, n, side}
"""
import hashlib
import math
import time
import traceback

from gq.auth import pass_id
from gq.playlog import log_play
from gq.points import check_ach, nameplate_of, pass_display, pass_record, st_max, st_inc
from gq.registry import register
from gq.rooms import MAX_NAME
from gq.store import LOCK, load_state, registered_pass, save_state
from urllib.parse import parse_qs, urlparse

# ---------- 市场参数 ----------
BUCKET_SECS = 30          # 一个价格 tick = 30 秒
HIST_KEEP = 240           # 每只股票留 240 个 bucket（2 小时）历史，画图用
START_CASH = 100000       # 模拟点初始资金
FEE_RATE = 0.001          # 佣金 0.1%（双边）
FEE_MIN = 5               # 单笔最低佣金
MAX_IDLE_BUCKETS = 50000  # 落后太多（服务器长期没人）就硬重同步，防开机巨卡
# 波动参数为**教学设定**：单 bucket σ≈0.4%（日化约 ±3~5%），比真实市场躁动，
# 让 30 秒一跳的图表有戏看；学习卡里会说明与真实市场的差异。
STOCKS = [
    {"id": "lhzg", "name": "小凛重工",   "base": 12.5, "drift": 0.00025, "vol": 0.0042},
    {"id": "fysh", "name": "肥鱼海鲜",   "base": 8.8,  "drift": 0.00018, "vol": 0.0050},
    {"id": "hgcm", "name": "红果传媒",   "base": 21.0, "drift": 0.00030, "vol": 0.0055},
    {"id": "bdm",  "name": "绊倒猫宠物", "base": 15.2, "drift": 0.00012, "vol": 0.0038},
    {"id": "mykj", "name": "摸鱼科技",   "base": 33.3, "drift": 0.00035, "vol": 0.0062},
    {"id": "oqck", "name": "鸥气抽卡",   "base": 6.6,  "drift": 0.00008, "vol": 0.0070},
    {"id": "ddzy", "name": "斗地主观光", "base": 18.8, "drift": 0.00020, "vol": 0.0035},
    {"id": "mjg",  "name": "麻将馆连锁", "base": 25.6, "drift": 0.00015, "vol": 0.0028},
]
STOCK_BY_ID = {s["id"]: s for s in STOCKS}


def _gauss(seed, k):
    """确定性标准正态：(seed, bucket) → N(0,1)。blake2b 摘要 → Box-Muller。"""
    h = hashlib.blake2b(("%s|%d" % (seed, k)).encode(), digest_size=8).digest()
    u1 = (int.from_bytes(h[:4], "big") + 1) / 4294967297.0
    u2 = int.from_bytes(h[4:], "big") / 4294967296.0
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


def _factor(stk, k):
    """bucket k 的单步收益因子：drift + vol·g，硬夹在 ±1.2%（防尾部爆仓）。"""
    r = stk["drift"] + stk["vol"] * _gauss(stk["id"], k)
    return max(-0.012, min(0.012, r))


def _today():
    return time.strftime("%Y-%m-%d")


def _safe(fn):
    """单游戏异常隔离（与 lianli 同约定）：任何异常回 500 JSON，不拖垮服务。"""
    def wrap(*args):
        try:
            return fn(*args)
        except Exception:
            traceback.print_exc()
            try:
                args[0]._json({"error": "模拟炒股开小差了，请稍后再试"}, 500)
            except Exception:
                pass
    return wrap


# ---------- 市场推进（调用方必须持 LOCK） ----------
def stocks_market(data):
    """取（必要时初始化）data["stocks"]["market"] 的活引用，返回 (mkt, created)
    created=True 表示本次才建市场，调用方必须落盘，否则新行情每次请求都重新初始化
    """
    root = data.setdefault("stocks", {})
    if not isinstance(root, dict):
        root = data["stocks"] = {}
    mkt = root.setdefault("market", {})
    created = not mkt
    if created:
        for s in STOCKS:
            mkt[s["id"]] = {"price": s["base"], "bucket": int(time.time() // BUCKET_SECS),
                            "day": _today(), "open": s["base"], "hist": [s["base"]]}
    return mkt, created


def stocks_tick(data):
    """把市场推进到当前 bucket。返回 True = 有变化（调用方据此落盘）。

    懒推进：只在有人轮询/交易时发生；落后 MAX_IDLE_BUCKETS 以上（长期没人来）
    直接重同步到当前 bucket（价格按当前价续），避免开机卡顿。
    """
    mkt, created = stocks_market(data)
    now_b = int(time.time() // BUCKET_SECS)
    day = _today()
    changed = created
    for s in STOCKS:
        m = mkt[s["id"]]
        b = m.get("bucket", now_b)
        if b >= now_b:
            continue
        if now_b - b > MAX_IDLE_BUCKETS:
            m["bucket"] = now_b
            m["hist"] = [m["price"]]
            changed = True
            continue
        p = m["price"]
        hist = m.setdefault("hist", [])
        for k in range(b + 1, now_b + 1):
            p = round(p * (1.0 + _factor(s, k)), 3)
            p = max(0.5, p)                      # 地板价 0.5，防退市归零画图炸掉
            hist.append(p)
        del hist[:-HIST_KEEP]
        m["price"] = p
        m["bucket"] = now_b
        if m.get("day") != day:
            m["day"] = day
            m["open"] = p                        # 新交易日：以跨天第一价开盘
        changed = True
    return changed


# ---------- 组合（调用方必须持 LOCK） ----------
def stocks_port(data, pid):
    """取（必要时按 10 万初始资金开）某通行证的模拟组合。"""
    ports = data["stocks"].setdefault("ports", {})
    port = ports.get(pid)
    if not port:
        port = {"cash": float(START_CASH), "shares": {}, "cost": {},
                "realized": 0.0, "trades": 0, "created": time.time()}
        ports[pid] = port
    return port


def _total(data, port, mkt):
    """总资产 = 现金 + Σ 持股×现价。"""
    return round(port["cash"] + sum(mkt[sid]["price"] * n for sid, n in port["shares"].items()), 2)


def stocks_trade(h, payload):
    """买入/卖出：side=buy|sell，n=股数（正整数，整股成交），佣金 0.1% 最低 5 点。"""
    pid = pass_id(payload)
    if not pid or not registered_pass(load_state(), pid):
        h._json({"error": "注册后才能交易，注册后会自动回到这里", "needRegister": True}, 403)
        return
    sid = str(payload.get("stock", ""))
    stk = STOCK_BY_ID.get(sid)
    if stk is None:
        h._json({"error": "没有这只股票"}, 400)
        return
    side = str(payload.get("side", "")).strip().lower()
    if side not in ("buy", "sell"):
        h._json({"error": "side 得是 buy 或 sell"}, 400)
        return
    try:
        n = int(payload.get("n"))
    except (TypeError, ValueError):
        h._json({"error": "股数得是正整数"}, 400)
        return
    if n <= 0 or n > 100000:
        h._json({"error": "股数得是 1~100000"}, 400)
        return
    with LOCK:
        data = load_state()
        if stocks_tick(data):
            pass                       # 顺路推进行情；是否落盘在下面统一判断
        mkt, _ = stocks_market(data)
        price = mkt[sid]["price"]
        port = stocks_port(data, pid)
        fee = round(max(FEE_MIN, n * price * FEE_RATE), 2)
        if side == "buy":
            cost = round(n * price + fee, 2)
            if port["cash"] < cost:
                h._json({"error": "模拟点不够：需 {}，现金只有 {}".format(cost, round(port["cash"], 2))}, 400)
                return
            port["cash"] = round(port["cash"] - cost, 2)
            old = port["shares"].get(sid, 0)
            avg = port["cost"].get(sid, 0.0)
            # 加权平均成本（含买入佣金摊进成本，与真实口径一致）
            port["cost"][sid] = round((avg * old + price * n + fee) / (old + n), 3)
            port["shares"][sid] = old + n
        else:
            have = port["shares"].get(sid, 0)
            if have < n:
                h._json({"error": "持股只有 {} 股，卖不了 {}".format(have, n)}, 400)
                return
            proceeds = round(n * price - fee, 2)
            port["cash"] = round(port["cash"] + proceeds, 2)
            realized = round((price - port["cost"].get(sid, price)) * n - fee, 2)
            port["realized"] = round(port["realized"] + realized, 2)
            port["shares"][sid] = have - n
            if port["shares"][sid] == 0:
                port["shares"].pop(sid, None)
                port["cost"].pop(sid, None)
        port["trades"] += 1
        total = _total(data, port, mkt)
        rec = pass_record(data, pid)
        st_inc(rec, "sk_trades")
        st_max(rec, "sk_peak", int(total))
        check_ach(data, pid, rec)
        log_play("stocks", pid, pass_display(data, pid), side, int(n),
                 extra={"stock": sid, "price": price, "fee": fee, "total": total})
        save_state(data)
        h._json({"state": stocks_view(data, pid)})
    return


def stocks_state(h):
    """GET /api/stocks/state：行情快照 + 我的组合 + 排行榜。

    顺路做市场懒推进（有变化才落盘）。匿名也能看盘和排行榜（me 缺省）。
    """
    qs = parse_qs(urlparse(h.path).query)
    pid = pass_id({"pass": qs.get("pass", [""])[0], "sig": qs.get("sig", [""])[0]})
    with LOCK:
        data = load_state()
        changed = stocks_tick(data)
        mkt, _ = stocks_market(data)
        if pid:
            port = stocks_port(data, pid)     # 查看即开户（只读初始化，落盘随变化）
            total = _total(data, port, mkt)
            rec = pass_record(data, pid)
            peak = rec.get("st", {}).get("sk_peak")
            st_max(rec, "sk_peak", int(total))
            if rec["st"]["sk_peak"] != peak:
                changed = True
        if changed:
            save_state(data)
        h._json({"state": stocks_view(data, pid)})
    return


def stocks_view(data, pid):
    """行情/组合/排行榜出站视图。调用方必须持 LOCK。"""
    mkt, _ = stocks_market(data)
    market = []
    for s in STOCKS:
        m = mkt[s["id"]]
        hist = m.get("hist", [])
        market.append({"id": s["id"], "name": s["name"],
                       "price": m["price"], "open": m.get("open", m["price"]),
                       "vol": round(s["vol"] * 100, 2), "drift": round(s["drift"] * 100, 3),
                       "chg": round((m["price"] / m["open"] - 1) * 100, 2) if m.get("open") else 0.0,
                       "hist": hist[-HIST_KEEP:]})
    me = None
    if pid:
        port = stocks_port(data, pid)
        holdings = [{"id": sid, "name": STOCK_BY_ID[sid]["name"], "shares": n,
                     "cost": port["cost"].get(sid, 0.0), "price": mkt[sid]["price"],
                     "mv": round(mkt[sid]["price"] * n, 2),
                     "pl": round((mkt[sid]["price"] - port["cost"].get(sid, 0.0)) * n, 2)}
                    for sid, n in sorted(port["shares"].items())]
        total = _total(data, port, mkt)
        me = {"cash": round(port["cash"], 2), "holdings": holdings,
              "total": total, "ret": round((total / START_CASH - 1) * 100, 2),
              "realized": round(port["realized"], 2), "trades": port["trades"],
              "np": nameplate_of(data, pid)}
    # 排行榜：按总资产降序 top10（只列注册过的组合）
    rows = []
    for p, port in data["stocks"].get("ports", {}).items():
        rows.append({"pid": p, "name": pass_display(data, p),
                     "total": _total(data, port, mkt), "trades": port.get("trades", 0)})
    rows.sort(key=lambda r: -r["total"])
    top = [{"name": r["name"], "np": nameplate_of(data, r["pid"]),
            "total": r["total"], "ret": round((r["total"] / START_CASH - 1) * 100, 2)}
           for r in rows[:10]]
    return {"market": market, "me": me, "top": top,
            "startCash": START_CASH, "bucketSecs": BUCKET_SECS,
            "feeRate": FEE_RATE, "feeMin": FEE_MIN,
            "serverNow": int(time.time() * 1000)}


_routes = {"trade": stocks_trade}

# import 即自注册：stocks 无房间概念，不进 ROOM_GAMES；GET state 走 state_fn
register("stocks", routes=_routes, state_fn=stocks_state)
