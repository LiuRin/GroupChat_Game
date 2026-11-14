# -*- coding: utf-8 -*-
"""tools/stock_sim.py -- 游戏股价格算式模拟器（设计验证用，非生产代码）

2026-11-14 游戏股批：动 gq/games/stocks.py 之前，先验证价格算式
    r = λ·(anchor/p − 1) + α·H⁺ + (v0 + β·H⁺)·g        （clamp ±CAP）
拿来做股票是否成立。红队评审（2026-11-14）的 P0/P1 场景在这里逐条复现成攻击组合，
跑出各策略的日均超额收益，超阈值即判 FAIL。

口径（v1.1 拍板）：
  - 信号 = 每小时去重真实玩家数：COUNT(DISTINCT pid)，pid≠'' 且 result 非 void；
    per-pid 每小时 ≤1 由 DISTINCT 天然成立——单人刷局一小时最多自产 +1
  - 单人游戏入池但波动缩放（SOLO_A/SOLO_B/SOLO_V0，用户拍板「单人的波动比较小」）
  - 漂移只取热度正异常 max(H,0)：没人玩=没消息=横盘，规避红队「长假集体阴跌」场景三
  - anchor 缓慢追随长期人气，速率与回归 λ 同阶（红队 P1-6 修法②，溢价建立/消退对称）
  - 做空 = 全额保证金：损失封顶本金，p≥2·p0 即惰性爆仓归零
  - mj_hand 并入 mj（麻将股一个信号源）；日常4（quiz/gacha/hb/board）与 stocks 不入池

判定阈值是 ⚖ 临时值，正式数值由经济批 econ_sim 拍板。佣金(0.1%)在小时级模拟里
忽略。判定 V1~V4 的含义见 print_verdict。

用法：
  python tools/stock_sim.py             # 真实 plays.db 回放 + 60 天合成×N + 攻击组合
  python tools/stock_sim.py --sweep     # 参数网格扫描（找 PASS 区）
  python tools/stock_sim.py --days 90 --runs 16
"""
import argparse
import math
import os
import random
import sqlite3
import sys
import time

if hasattr(sys.stdout, "reconfigure"):     # Windows GBK 控制台兜底
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ---------- 参数（全部小时口径；引擎落地时要按 per-subtick 原生定义再折算，
# 见红队 P1-9 √N 陷阱——模拟器只验证小时级行为） ----------
FACE = 10.0          # 面值（pts）
CAP = 0.08           # 单小时涨跌停 ±8%
FLOOR = 0.5          # 地板价
LAM = 0.02           # λ 回归速率/小时（≈2%/小时，向 anchor 收敛）
ALPHA = 0.02         # α 热度方向项峰值（H=1 时）
BETA = 0.03          # β 热度波动放大峰值
V0 = 0.02            # v0 基础噪声 σ/小时
KAPPA = 2.0          # κ 信号刻度（去重 pid 数量纲）
ZETA = 1.0           # anchor 对长期人气 EMA 的敏感度
SOLO_A = 0.3         # 单人游戏 α 缩放（用户拍板：单人波动小）
SOLO_B = 0.5         # 单人游戏 β 缩放
SOLO_V0 = 0.7        # 单人游戏基础噪声缩放
BASIS_DAYS = 14      # 同时段基线窗口（红队：覆盖两个周末）
FARMER_HOURS = range(18, 24)   # 刷手每天干活的时段

# 判定阈值（⚖ 临时）
TH_SNIPE = 0.005     # 尖峰做空/地板狙击日均超额 ≤0.5% 资金 = PASS
TH_FARMER = 0.015    # 七股刷手税前日均 ≤1.5% = PASS（超了靠 pts 日帽兜底但要人工看）
TH_CLAMP = 0.05      # clamp 触发率 ≤5%
TH_NIGHT = 1.2       # 夜间(2-7点)均|r| ≤ 白天(18-23点)×1.2（安静期不该更疯）

SOLO_IDS = {"rx", "chimp", "num", "seq", "mines", "rogue", "gomokuai"}
EXCLUDE_IDS = {"quiz", "gacha", "hb", "hongbao", "board", "stocks", "rt", "memory"}
MERGE_IDS = {"mj_hand": "mj"}   # 麻将股合并信号源


def poisson(mu, rng):
    """Knuth 小 μ 泊松，stdlib 够用。"""
    if mu <= 0:
        return 0
    L = math.exp(-mu)
    k, p = 0, 1.0
    while True:
        p *= rng.random()
        if p <= L:
            return k
        k += 1


# ---------- 信号 ----------
def load_real_signals(db_path):
    """从 plays.db 读每小时去重真实玩家数。返回 (signals, span_hours, meta)
    signals: {gid: {hour_index: n_pids}}，hour_index 对齐全站最早一条记录。
    """
    c = sqlite3.connect("file:%s?mode=ro" % db_path.replace("\\", "/"), uri=True)
    rows = c.execute(
        "SELECT game, ts, pid, result FROM plays"
        " WHERE pid != '' AND result NOT LIKE 'void%'").fetchall()
    c.close()
    if not rows:
        return {}, 0, {}
    t0 = min(time.mktime(time.strptime(r[1], "%Y-%m-%d %H:%M:%S")) for r in rows)
    sig = {}
    for game, ts, pid, _res in rows:
        gid = MERGE_IDS.get(game, game)
        if gid in EXCLUDE_IDS:
            continue
        h = int((time.mktime(time.strptime(ts, "%Y-%m-%d %H:%M:%S")) - t0) // 3600)
        sig.setdefault(gid, {}).setdefault(h, set()).add(pid)
    out = {g: {h: len(p) for h, p in hs.items()} for g, hs in sig.items()}
    span = max(max(hs) for hs in out.values()) + 1
    meta = {g: sum(hs.values()) for g, hs in out.items()}
    return out, span, meta


def classify(gids):
    """池子分类：solo / multi。"""
    solo = sorted(g for g in gids if g in SOLO_IDS)
    multi = sorted(g for g in gids if g not in SOLO_IDS)
    return solo, multi


def synth_signals(base, days, rng, events_out=None):
    """合成信号：真实数据标定的基础热度 × 昼夜曲线 × 周末加成 × 泊松噪声，
    多人游戏叠加「组织者牌局」（傍晚 2-4 小时 3-8 人小高峰）。"""
    sig = {g: {} for g in base}
    PM = prof_mean()
    for g, mu in base.items():
        for d in range(days):
            weekend = 1.5 if d % 7 in (5, 6) else 1.0
            # 组织者牌局：多人游戏每隔几天来一场
            if g not in SOLO_IDS and rng.random() < min(0.85, 0.25 + mu * 2):
                start = d * 24 + rng.choice([19, 20, 21, 22])
                dur = rng.choice([2, 3, 4])
                surge = rng.randint(3, 8)
                if events_out is not None:
                    events_out.append({"gid": g, "t0": start, "t1": start + dur})
                for h in range(start, start + dur):
                    sig[g][h] = sig[g].get(h, 0) + surge
            for h in range(d * 24, d * 24 + 24):
                hour_of_day = h % 24
                # 昼夜曲线：21 点为峰，凌晨≈0.15
                prof = 0.15 + 1.0 * math.exp(-0.5 * ((hour_of_day - 21) / 2.2) ** 2)
                n = poisson(mu * prof * weekend / PM, rng)
                if n:
                    sig[g][h] = sig[g].get(h, 0) + n
    return sig


_PROF = None
def prof_mean():
    """昼夜曲线的全天均值（归一用，避免基础热度被曲线整体抬高）。"""
    global _PROF
    if _PROF is None:
        _PROF = sum(0.15 + 1.0 * math.exp(-0.5 * ((h - 21) / 2.2) ** 2)
                    for h in range(24)) / 24.0
    return _PROF


# ---------- 价格引擎 ----------
class Mkt:
    """一只股票的小时级状态。"""

    def __init__(self, gid, solo, prm):
        self.gid, self.solo, self.prm = gid, solo, prm
        self.p = FACE
        self.anchor = FACE
        self.B = [1.0] * 24            # 同时段基线（种子=1.0，红队 P2-11）
        self.hema = 0.0                # 长期人气 EMA（anchor 驱动）
        self.rows = []                 # (t, p, r, H, anchor)

    def step(self, t, S, rng):
        prm = self.prm
        slot = t % 24
        B = self.B[slot]
        H = math.tanh((S - B) / prm["kappa"])
        # 基线 EMA：该时段每 24h 更新一次，时间常数≈14 天
        self.B[slot] = B + (S - B) / (BASIS_DAYS * 1.0)
        # 长期人气 EMA：速率与 λ 同阶（溢价建立/消退对称）
        self.hema += (H - self.hema) * min(prm["lam"], 0.05)
        # 人气溢价只向上：冷门股锚=面值（不是面值以下）——否则全市场阴跌（红队场景三
        # 会从 anchor 通道复活）。退热=锚回落到面值，不击穿。
        target = max(FACE, min(3 * FACE, FACE * (1 + ZETA * max(self.hema, 0.0))))
        self.anchor += prm["lam"] * (target - self.anchor)
        # 单人游戏缩放（v1.1 用户拍板）
        sa = prm["alpha"] * (SOLO_A if self.solo else 1.0)
        sb = prm["beta"] * (SOLO_B if self.solo else 1.0)
        sv = prm["v0"] * (SOLO_V0 if self.solo else 1.0)
        Hp = max(H, 0.0)
        r = prm["lam"] * (self.anchor / self.p - 1) + sa * Hp + (sv + sb * Hp) * rng.gauss(0, 1)
        r = max(-CAP, min(CAP, r))
        self.p = max(FLOOR, self.p * (1 + r))
        self.rows.append((t, self.p, r, H, self.anchor))
        return r


def run_signals(signals, solo_ids, days, prm, rng, farmer=False):
    """跑一段信号 → 每股的 (p, r, H, anchor) 序列 + 市场级指标。"""
    t0_day = 0
    mkts = {}
    for g in signals:
        mkts[g] = Mkt(g, g in solo_ids, prm)
    clamp_n = clamp_all = floor_n = all_n = 0
    r_night = r_day = n_night = n_day = 0
    for t in range(days * 24):
        for g, m in mkts.items():
            S = signals.get(g, {}).get(t, 0)
            if farmer and m.solo and (t % 24) in FARMER_HOURS:
                S += 1
            r = m.step(t, S, rng)
            clamp_n += abs(r) >= CAP - 1e-9
            floor_n += m.p <= FLOOR + 1e-9
            all_n += 1
            if 2 <= t % 24 <= 7:
                r_night += abs(r); n_night += 1
            elif 18 <= t % 24 <= 23:
                r_day += abs(r); n_day += 1
    return mkts, {
        "clamp_rate": clamp_n / max(1, all_n),
        "floor_rate": floor_n / max(1, all_n),
        "night_ratio": (r_night / max(1, n_night)) / max(1e-9, r_day / max(1, n_day)),
        "max_p": max(m.p for m in mkts.values()),
        "min_p": min(m.p for m in mkts.values()),
        "crash_hours": sum(1 for m in mkts.values() for row in m.rows if row[2] <= -0.07),
    }


# ---------- 攻击组合（红队场景逐条复现） ----------
def batt_buyhold(mkts, days):
    """基准：第一天等权全买入拿到最后。"""
    n = len(mkts)
    tot = sum(m.rows[-1][1] / m.rows[0][1] for m in mkts.values()) / n
    return (tot - 1) / days


def batt_spike_short(mkts, days):
    """红队场景一：热度尖峰散场后做空 6 小时（准确定性衰减段）。"""
    pnl = 0.0
    q = 0.15
    for m in mkts.values():
        rows = m.rows
        for i in range(1, len(rows) - 6):
            if rows[i - 1][3] >= 0.5 and rows[i][3] < 0.3:
                v = 1.0
                wiped = False
                for j in range(i + 1, i + 7):
                    v *= (1 - rows[j][2])
                    if rows[j][1] >= 2 * rows[i][1]:
                        v = 0.0; wiped = True; break
                pnl += (v - 1) * q
                if wiped:
                    break
    return pnl / days


def batt_floor_snipe(mkts, days):
    """红队场景二：p<0.6·anchor 时接刀，等 λ 拉回 0.95·anchor。"""
    pnl = 0.0
    q = 0.15
    for m in mkts.values():
        rows = m.rows
        i = 0
        while i < len(rows):
            t, p, _r, _H, a = rows[i]
            if p < 0.6 * a:
                exit_i = next((j for j in range(i, min(i + 48, len(rows)))
                               if rows[j][1] >= 0.95 * a), min(i + 48, len(rows) - 1))
                pnl += (rows[exit_i][1] / p - 1) * q
                i = exit_i + 1
            else:
                i += 1
    return pnl / days


def batt_farmer(mkts_farmer, days):
    """红队 P0-1：七股刷手，资金均摊单人池，18-24 点满仓吃 α（税前）。"""
    solo = [m for m in mkts_farmer.values() if m.solo]
    if not solo:
        return 0.0
    w = 1.0 / len(solo)
    pnl = 0.0
    for m in solo:
        for (t, _p, r, _H, _a) in m.rows:
            if (t % 24) in FARMER_HOURS:
                pnl += r * w
    return pnl / days


def batt_organizer(mkts, events, days):
    """设计内溢价：提前 2 小时知道牌局，做多到散场+1。"""
    pnl = 0.0
    q = 0.2
    for ev in events:
        m = mkts.get(ev["gid"])
        if not m:
            continue
        rows = {r[0]: r for r in m.rows}
        i0, i1 = ev["t0"] - 2, ev["t1"] + 1
        if i0 in rows and i1 in rows:
            pnl += (rows[i1][1] / rows[i0][1] - 1) * q
    return pnl / days


# ---------- 判定 ----------
def verdict(m, bat):
    lines = []
    ok1 = m["clamp_rate"] <= TH_CLAMP and m["floor_rate"] <= 0.01 and m["max_p"] <= 5 * FACE
    lines.append(("V1 价格健全性", ok1,
                  "clamp率%.1f%% 地板触率%.2f%% 最高价%.1f 最低价%.1f 夜间比%.2f"
                  % (m["clamp_rate"] * 100, m["floor_rate"] * 100, m["max_p"], m["min_p"], m["night_ratio"])))
    for name, ev, th, note in [
        ("V2 尖峰散场做空", bat["spike"], TH_SNIPE, "红队场景一"),
        ("V3 地板狙击", bat["snipe"], TH_SNIPE, "红队场景二"),
        ("V4 七股刷手(税前)", bat["farmer"], TH_FARMER, "红队P0-1;超了靠pts日帽兜底"),
    ]:
        ok = ev <= th
        lines.append((name, ok, "%+.2f%%/天 阈值%.1f%% %s" % (ev * 100, th * 100, note)))
    lines.append(("V5 夜间不比白天疯", m["night_ratio"] <= TH_NIGHT, "夜间/白天 |r| 比 %.2f" % m["night_ratio"]))
    return lines


def print_report(title, m, bat, org_ev=None):
    print("\n== %s ==" % title)
    print("  策略              日均EV(占资金)   判定")
    print("  买入持有(基准)     %+.2f%%/天" % (bat["hold"] * 100))
    for name, ok, detail in verdict(m, bat):
        print("  %-16s %s   %s  [%s]" % (name, "PASS" if ok else "FAIL⚠", detail, "√" if ok else "✗"))
    if org_ev is not None:
        print("  组织者溢价(设计内) %+.2f%%/天" % (org_ev * 100))


# ---------- 主流程 ----------
def load_params(args):
    return {"lam": args.lam, "alpha": args.alpha, "beta": args.beta,
            "v0": args.v0, "kappa": args.kappa}


def run_battery(signals, solo_ids, days, prm, runs, seed0, events_fn=None):
    agg = {"hold": 0.0, "spike": 0.0, "snipe": 0.0, "farmer": 0.0, "org": 0.0}
    met = None
    for i in range(runs):
        rng = random.Random(seed0 + i)
        mkts, met = run_signals(signals, solo_ids, days, prm, rng)
        agg["hold"] += batt_buyhold(mkts, days)
        agg["spike"] += batt_spike_short(mkts, days)
        agg["snipe"] += batt_floor_snipe(mkts, days)
        # 刷手：同一批 seed 的信号注入 +1 后重跑
        rng2 = random.Random(seed0 + i)
        fmkts, _ = run_signals(signals, solo_ids, days, prm, rng2, farmer=True)
        agg["farmer"] += batt_farmer(fmkts, days)
        if events_fn:
            evs = events_fn(rng)
            agg["org"] += batt_organizer(mkts, evs, days)
    for k in agg:
        agg[k] /= runs
    return agg, met


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plays.db"))
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--lam", type=float, default=LAM)
    ap.add_argument("--alpha", type=float, default=ALPHA)
    ap.add_argument("--beta", type=float, default=BETA)
    ap.add_argument("--v0", type=float, default=V0)
    ap.add_argument("--kappa", type=float, default=KAPPA)
    args = ap.parse_args()
    prm = load_params(args)

    # 1) 真实回放
    real, span, meta = load_real_signals(args.db)
    if real:
        solo, multi = classify(real.keys())
        print("真实 plays.db：%.1f 天，池子 %d 只（单人 %s | 多人 %s）"
              % (span / 24.0, len(real), ",".join(solo) or "-", ",".join(multi)))
        print("去重玩家·小时 总量：" + " ".join("%s=%d" % kv for kv in sorted(meta.items(), key=lambda x: -x[1])))
        agg, met = run_battery(real, set(solo), span // 24, prm, runs=3, seed0=1)
        print_report("真实回放 %.1f 天（信号真实、噪声 synthetic rng；天数短 EV 噪声大）"
                     % (span / 24.0), met, agg)
    else:
        print("plays.db 无数据或不存在，跳过真实回放")

    # 2) 合成战场（真实数据标定基础热度，60 天才够 14 天基线长出来）
    if real:
        # 合成战场的基础热度 = 真实数据的「平均每小时去重玩家数」
        base = {g: sum(hs.values()) / max(1.0, max(hs) + 1) for g, hs in real.items()}
    else:
        base = {"spy": 1.5, "mj": 1.2, "gomoku": 0.8, "rx": 0.1, "mines": 0.3,
                "draw": 0.05, "liar": 0.5, "ddz": 0.6, "lianli": 0.2}
    solo_ids = set(g for g in base if g in SOLO_IDS)

    def gen(rng):
        evs = []
        sig = synth_signals(base, args.days, rng, evs)
        return sig, evs

    # 预生成各 run 的信号与事件（组织者要用同一条路径的事件）
    runs_data = []
    for i in range(args.runs):
        rng = random.Random(1000 + i)
        sig, evs = gen(rng)
        runs_data.append((sig, evs))
    agg = {"hold": 0.0, "spike": 0.0, "snipe": 0.0, "farmer": 0.0, "org": 0.0}
    met = None
    for i, (sig, evs) in enumerate(runs_data):
        rng = random.Random(2000 + i)
        mkts, met = run_signals(sig, solo_ids, args.days, prm, rng)
        agg["hold"] += batt_buyhold(mkts, args.days)
        agg["spike"] += batt_spike_short(mkts, args.days)
        agg["snipe"] += batt_floor_snipe(mkts, args.days)
        rng2 = random.Random(2000 + i)
        fmkts, _ = run_signals(sig, solo_ids, args.days, prm, rng2, farmer=True)
        agg["farmer"] += batt_farmer(fmkts, args.days)
        agg["org"] += batt_organizer(mkts, evs, args.days)
    for k in agg:
        agg[k] /= args.runs
    print_report("合成战场 %d 天 × %d run（基础热度取自真实数据）" % (args.days, args.runs), met, agg, agg["org"])

    # 3) 参数扫描
    if args.sweep:
        print("\n== 参数扫描（PASS 判定同上；目标=找全绿区） ==")
        print("%-28s %8s %8s %8s %8s %s" % ("λ/α/β/v0/κ", "做空", "狙击", "刷手", "clamp%", "判定"))
        for lam in (0.01, 0.02, 0.04):
            for alpha in (0.01, 0.02):
                for beta in (0.02, 0.04):
                    for v0 in (0.02, 0.03):
                        for kap in (1.5, 3.0):
                            p = {"lam": lam, "alpha": alpha, "beta": beta, "v0": v0, "kappa": kap}
                            a = {"hold": 0.0, "spike": 0.0, "snipe": 0.0, "farmer": 0.0}
                            mm = None
                            for i in range(6):
                                sig = gen(random.Random(3000 + i))[0]
                                rng = random.Random(4000 + i)
                                mkts, mm = run_signals(sig, solo_ids, args.days, p, rng)
                                a["hold"] += batt_buyhold(mkts, args.days)
                                a["spike"] += batt_spike_short(mkts, args.days)
                                a["snipe"] += batt_floor_snipe(mkts, args.days)
                                rng2 = random.Random(4000 + i)
                                fmkts, _ = run_signals(sig, solo_ids, args.days, p, rng2, farmer=True)
                                a["farmer"] += batt_farmer(fmkts, args.days)
                            for k in a:
                                a[k] /= 6
                            ok = (a["spike"] <= TH_SNIPE and a["snipe"] <= TH_SNIPE
                                  and a["farmer"] <= TH_FARMER and mm["clamp_rate"] <= TH_CLAMP)
                            print("%-28s %7.2f%% %7.2f%% %7.2f%% %7.1f%% %s"
                                  % ("%.3f/%.3f/%.3f/%.3f/%.1f" % (lam, alpha, beta, v0, kap),
                                     a["spike"] * 100, a["snipe"] * 100, a["farmer"] * 100,
                                     mm["clamp_rate"] * 100, "PASS" if ok else "fail"))


if __name__ == "__main__":
    main()
