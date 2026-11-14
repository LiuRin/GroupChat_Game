# -*- coding: utf-8 -*-
"""tools/stock_sim.py -- 游戏股价格算式模拟器（设计验证用，非生产代码）

2026-11-14 游戏股批：动 gq/games/stocks.py 之前，先验证价格算式
    H = tanh(h_breadth + wInt·h_intense + wEvt·e_event)
    r = λ·(anchor/p − 1) + α·max(H,0) + (v0 + β·max(H,0))·g        （clamp ±CAP）
拿来做股票是否成立。红队评审（2026-11-14）的 P0/P1 场景在这里逐条复现成攻击组合，
跑出各策略的日均超额收益，超阈值即判 FAIL。

口径（v1.1 拍板 + 同日多信号批）：
  - 通道①热度 = 每小时去重真实玩家数（COUNT(DISTINCT pid)，pid≠'' 且非 void）
  - 通道②强度 = per-pid 饱和局数（每人第 1/2/3 局按 [1, .5, .25] 计权封顶 1.75
    人当量——**裸局数绝不进信号**，红队 P0-1：一人挂机 30~80 行/小时免费印 α）
  - 通道③事件 = 役满等高光事件，每游戏每小时 ≤1 次；**事件是新闻，绝不进任何 EMA**
  - 单人游戏入池但波动缩放（SOLO_A/SOLO_B/SOLO_V0，用户拍板「单人的波动比较小」）
  - 漂移只取 max(H,0)：没人玩=没消息=横盘，规避红队「长假集体阴跌」场景三
  - anchor 缓慢追随长期人气，速率与回归 λ 同阶（红队 P1-6 修法②，溢价建立/消退对称）
  - 做空 = 全额保证金：损失封顶本金，p≥2·p0 即惰性爆仓归零
判定阈值是 ⚖ 临时值，正式数值由经济批 econ_sim 拍板。佣金(0.1%)在小时级模拟里忽略。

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

# ---------- 参数（全部小时口径；引擎落地时按 per-subtick 原生定义再折算，
# 见红队 P1-9 √N 陷阱——模拟器只验证小时级行为） ----------
FACE = 10.0          # 面值（pts）
CAP = 0.08           # 单小时涨跌停 ±8%
FLOOR = 0.5          # 地板价
LAM = 0.02           # λ 回归速率/小时
ALPHA = 0.02         # α 热度方向项峰值（H=1 时）
BETA = 0.03          # β 热度波动放大峰值
V0 = 0.02            # v0 基础噪声 σ/小时
KAPPA = 2.0          # κ 热度通道刻度（去重 pid 数量纲）
KAPPA_R = 3.0        # κ_r 强度通道刻度（饱和局数数量纲）
W_INT = 0.6          # 强度通道权重
W_EVT = 3.0          # 事件通道权重（役满脉冲）
SAT_W = (1.0, 0.5, 0.25)   # 每人第 1/2/3 局饱和权重
ZETA = 1.0           # anchor 对长期人气 EMA 的敏感度
SOLO_A = 0.3         # 单人游戏 α 缩放（用户拍板）
SOLO_B = 0.5         # 单人游戏 β 缩放
SOLO_V0 = 0.7        # 单人游戏基础噪声缩放
BASIS_DAYS = 14      # 同时段基线窗口
FARMER_HOURS = range(18, 24)   # 刷手每天干活的时段

TH_SNIPE = 0.005     # 尖峰做空/地板狙击日均超额 ≤0.5% 资金 = PASS（⚖ 临时）
TH_FARMER = 0.015    # 七股刷手税前日均 ≤1.5% = PASS（超了靠 pts 日帽兜底但要人工看）
TH_CLAMP = 0.05      # clamp 触发率 ≤5%
TH_NIGHT = 1.2       # 夜间(2-7点)均|r| ≤ 白天(18-23点)×1.2（安静期不该更疯）
TH_EVT = 0.081       # 事件小时 |r| ≤ clamp±0.001（事件脉冲被涨跌停天然封顶）

SOLO_IDS = {"rx", "chimp", "num", "seq", "mines", "rogue", "gomokuai"}
EXCLUDE_IDS = {"quiz", "gacha", "hb", "hongbao", "board", "stocks", "rt", "memory"}
MERGE_IDS = {"mj_hand": "mj"}
EVT_GAMES = {"mj", "rogue"}   # 演示事件挂在哪些游戏上（役满/大胡场面）


def poisson(mu, rng):
    if mu <= 0:
        return 0
    L = math.exp(-mu)
    k, p = 0, 1.0
    while True:
        p *= rng.random()
        if p <= L:
            return k
        k += 1


def sat_count(pid_rows, weights=SAT_W):
    """饱和局数：每人第 1/2/3 局按权重计，第 4 局起 0——单人挂机上限 1.75 人当量。"""
    return round(sum(weights[min(n, len(weights)) - 1] for n in pid_rows.values()), 3)


# ---------- 信号 ----------
def load_real_signals(db_path):
    """plays.db → (去重人数, 饱和局数, 事件) 三通道小时序列。返回 (sig, sat, evt, span, meta)。"""
    c = sqlite3.connect("file:%s?mode=ro" % db_path.replace("\\", "/"), uri=True)
    rows = c.execute(
        "SELECT game, ts, pid, result, extra FROM plays"
        " WHERE pid != '' AND result NOT LIKE 'void%'").fetchall()
    c.close()
    if not rows:
        return {}, {}, {}, 0, {}
    t0 = min(time.mktime(time.strptime(r[1], "%Y-%m-%d %H:%M:%S")) for r in rows)
    cnt, evt = {}, {}
    for game, ts, pid, _res, extra in rows:
        gid = MERGE_IDS.get(game, game)
        if gid in EXCLUDE_IDS:
            continue
        h = int((time.mktime(time.strptime(ts, "%Y-%m-%d %H:%M:%S")) - t0) // 3600)
        cnt.setdefault(gid, {}).setdefault(h, {})
        cnt[gid][h][pid] = cnt[gid][h].get(pid, 0) + 1
        if game in EVT_GAMES and extra and '"ym": true' in extra:
            evt.setdefault(gid, {})[h] = 1
    sig, sat = {}, {}
    for g, hs in cnt.items():
        sig[g] = {h: len(p) for h, p in hs.items()}
        sat[g] = {h: sat_count(p) for h, p in hs.items()}
    span = max(max(hs) for hs in sig.values()) + 1
    meta = {g: sum(hs.values()) for g, hs in sig.items()}
    return sig, sat, evt, span, meta


def classify(gids):
    return sorted(g for g in gids if g in SOLO_IDS), sorted(g for g in gids if g not in SOLO_IDS)


def prof(hour_of_day):
    """昼夜曲线：21 点为峰，凌晨约 0.15。"""
    return 0.15 + 1.0 * math.exp(-0.5 * ((hour_of_day - 21) / 2.2) ** 2)


_PROF = None
def prof_mean():
    global _PROF
    if _PROF is None:
        _PROF = sum(prof(h) for h in range(24)) / 24.0
    return _PROF


def synth_signals(base, days, rng):
    """合成 (去重人数, 饱和局数, 事件)：真实热度画像 × 昼夜 × 周末 × 泊松，
    多人游戏叠加组织者牌局；强度=每人偶尔复刷（饱和封顶）；事件稀疏脉冲。"""
    PM = prof_mean()
    sig, sat, evt = {g: {} for g in base}, {g: {} for g in base}, {}
    for g, mu in base.items():
        for d in range(days):
            weekend = 1.5 if d % 7 in (5, 6) else 1.0
            if g not in SOLO_IDS and rng.random() < min(0.85, 0.25 + mu * 2):
                start = d * 24 + rng.choice([19, 20, 21, 22])
                dur = rng.choice([2, 3, 4])
                surge = rng.randint(3, 8)
                for h in range(start, start + dur):
                    sig[g][h] = sig[g].get(h, 0) + surge
            if g in EVT_GAMES and rng.random() < 0.02:      # 役满级场面：每周一两次量级
                eh = d * 24 + rng.choice([19, 20, 21, 22, 23])
                evt.setdefault(g, {})[eh] = 1
            for h in range(d * 24, d * 24 + 24):
                n = poisson(mu * prof(h % 24) * weekend / PM, rng)
                if n:
                    sig[g][h] = sig[g].get(h, 0) + n
                    # 强度：每位玩家偶尔复刷，饱和封顶 1.75×人数
                    sat[g][h] = min(1.75 * sig[g][h],
                                    sig[g][h] + poisson(0.35 * sig[g][h], rng))
    return sig, sat, evt


# ---------- 价格引擎 ----------
class Mkt:
    def __init__(self, gid, solo, prm):
        self.gid, self.solo, self.prm = gid, solo, prm
        self.p = FACE
        self.anchor = FACE
        self.B = [1.0] * 24            # 热度基线（种子 1.0，红队 P2-11）
        self.BR = [1.0] * 24           # 强度基线
        self.hema = 0.0
        self.rows = []

    def step(self, t, S, R, e, rng):
        prm = self.prm
        slot = t % 24
        B = self.B[slot]
        h_b = math.tanh((S - B) / prm["kappa"])
        self.B[slot] = B + (S - B) / 14.0
        BR = self.BR[slot]
        h_i = math.tanh((R - BR) / prm.get("kappaR", KAPPA_R))
        self.BR[slot] = BR + (R - BR) / 14.0
        H = math.tanh(h_b + prm.get("wInt", W_INT) * h_i + prm.get("wEvt", W_EVT) * e)
        self.hema += (H - self.hema) * min(prm["lam"], 0.05)   # hema 吃合成后的总量；事件是一次性新闻不单独沉淀
        target = max(FACE, min(3 * FACE, FACE * (1 + ZETA * max(self.hema, 0.0))))
        self.anchor += prm["lam"] * (target - self.anchor)
        sa = prm["alpha"] * (SOLO_A if self.solo else 1.0)
        sb = prm["beta"] * (SOLO_B if self.solo else 1.0)
        sv = prm["v0"] * (SOLO_V0 if self.solo else 1.0)
        Hp = max(H, 0.0)
        r = prm["lam"] * (self.anchor / self.p - 1) + sa * Hp + (sv + sb * Hp) * rng.gauss(0, 1)
        r = max(-CAP, min(CAP, r))
        self.p = max(FLOOR, round(self.p * (1 + r), 3))
        self.rows.append((t, self.p, r, H, self.anchor, e))
        return r


def run_signals(signals, sat, evt, solo_ids, days, prm, rng, farmer=False):
    mkts = {g: Mkt(g, g in solo_ids, prm) for g in signals}
    clamp_n = all_n = floor_n = 0
    r_night = r_day = n_night = n_day = 0
    evt_max = 0.0
    for t in range(days * 24):
        for g, m in mkts.items():
            S = signals.get(g, {}).get(t, 0)
            R = sat.get(g, {}).get(t, 0)
            e = evt.get(g, {}).get(t, 0)
            if farmer and m.solo and (t % 24) in FARMER_HOURS:
                S += 1
                R += 1.75                       # 刷局者：去重+1、饱和顶格+1.75
            r = m.step(t, S, R, e, rng)
            clamp_n += abs(r) >= CAP - 1e-9
            floor_n += m.p <= FLOOR + 1e-9
            all_n += 1
            if e:
                evt_max = max(evt_max, abs(r))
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
        "evt_max_r": evt_max,
        "crash_hours": sum(1 for m in mkts.values() for row in m.rows if row[2] <= -0.07),
    }


# ---------- 攻击组合（红队场景逐条复现） ----------
def batt_buyhold(mkts, days):
    n = len(mkts)
    tot = sum(m.rows[-1][1] / m.rows[0][1] for m in mkts.values()) / n
    return (tot - 1) / days


def batt_spike_short(mkts, days):
    """红队场景一：热度尖峰散场后做空 6 小时。"""
    pnl, q = 0.0, 0.15
    for m in mkts.values():
        rows = m.rows
        for i in range(1, len(rows) - 6):
            if rows[i - 1][3] >= 0.5 and rows[i][3] < 0.3:
                v = 1.0
                for j in range(i + 1, i + 7):
                    v *= (1 - rows[j][2])
                    if rows[j][1] >= 2 * rows[i][1]:
                        v = 0.0
                        break
                pnl += (v - 1) * q
                break
    return pnl / days


def batt_floor_snipe(mkts, days):
    """红队场景二：p<0.6·anchor 接刀，等 λ 拉回。"""
    pnl, q = 0.0, 0.15
    for m in mkts.values():
        rows = m.rows
        i = 0
        while i < len(rows):
            t, p, _r, _H, a, _e = rows[i]
            if p < 0.6 * a:
                exit_i = next((j for j in range(i, min(i + 48, len(rows)))
                               if rows[j][1] >= 0.95 * a), min(i + 48, len(rows) - 1))
                pnl += (rows[exit_i][1] / p - 1) * q
                i = exit_i + 1
            else:
                i += 1
    return pnl / days


def batt_farmer(mkts_farmer, days):
    """红队 P0-1：七股刷手（去重+1、饱和+1.75），资金均摊单人池（税前）。"""
    solo = [m for m in mkts_farmer.values() if m.solo]
    if not solo:
        return 0.0
    w = 1.0 / len(solo)
    pnl = 0.0
    for m in solo:
        for (t, _p, r, _H, _a, _e) in m.rows:
            if (t % 24) in FARMER_HOURS:
                pnl += r * w
    return pnl / days


def batt_organizer(mkts, events, days):
    """设计内溢价：提前 2 小时知道牌局，做多到散场+1。"""
    pnl, q = 0.0, 0.2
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
    ok1 = (m["clamp_rate"] <= TH_CLAMP and m["floor_rate"] <= 0.01
           and m["max_p"] <= 5 * FACE and m["evt_max_r"] <= TH_EVT)
    lines.append(("V1 价格健全性(含事件封顶)", ok1,
                  "clamp率%.1f%% 地板触率%.2f%% 最高价%.1f 夜间比%.2f 事件|r|max=%.3f"
                  % (m["clamp_rate"] * 100, m["floor_rate"] * 100, m["max_p"], m["night_ratio"], m["evt_max_r"])))
    for name, ev, th, note in [
        ("V2 尖峰散场做空", bat["spike"], TH_SNIPE, "红队场景一"),
        ("V3 地板狙击", bat["snipe"], TH_SNIPE, "红队场景二"),
        ("V4 七股刷手(税前)", bat["farmer"], TH_FARMER, "红队P0-1;饱和封顶后重测"),
    ]:
        lines.append((name, ev <= th, "%+.2f%%/天 阈值%.1f%% %s" % (ev * 100, th * 100, note)))
    lines.append(("V5 夜间不比白天疯", m["night_ratio"] <= TH_NIGHT,
                  "夜间/白天 |r| 比 %.2f" % m["night_ratio"]))
    return lines


def print_report(title, m, bat, org_ev=None):
    print("\n== %s ==" % title)
    print("  策略              日均EV(占资金)   判定")
    print("  买入持有(基准)     %+.2f%%/天" % (bat["hold"] * 100))
    for name, ok, detail in verdict(m, bat):
        print("  %-20s %s   %s  [%s]" % (name, "PASS" if ok else "FAIL⚠", detail, "√" if ok else "✗"))
    if org_ev is not None:
        print("  组织者溢价(设计内) %+.2f%%/天" % (org_ev * 100))


def run_battery(prepared, solo_ids, days, prm, seed_base=0):
    """prepared: [(sig, sat, evt), ...] 每个 run 一套信号（同 seed 噪声复用）。"""
    agg = {"hold": 0.0, "spike": 0.0, "snipe": 0.0, "farmer": 0.0, "org": 0.0}
    met = None
    for i, (sig, sat, evt) in enumerate(prepared):
        rng = random.Random(seed_base + i)
        mkts, met = run_signals(sig, sat, evt, solo_ids, days, prm, rng)
        agg["hold"] += batt_buyhold(mkts, days)
        agg["spike"] += batt_spike_short(mkts, days)
        agg["snipe"] += batt_floor_snipe(mkts, days)
        fmkts, _ = run_signals(sig, sat, evt, solo_ids, days, prm, random.Random(seed_base + i), farmer=True)
        agg["farmer"] += batt_farmer(fmkts, days)
        agg["org"] += batt_organizer(mkts, evt_like_events(evt), days)
    for k in agg:
        agg[k] /= len(prepared)
    return agg, met


def evt_like_events(evt):
    """事件通道 → organizer 形状（假装提前知道役满也是事件交易）。"""
    out = []
    for gid, hs in (evt or {}).items():
        for h in sorted(hs):
            out.append({"gid": gid, "t0": h + 1, "t1": h + 2})
    return out


def gen_prepared(base, days, runs, solo_ids):
    out = []
    for i in range(runs):
        rng = random.Random(1000 + i)
        sig, sat, evt = synth_signals(base, days, rng)
        out.append((sig, sat, evt))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plays.db"))
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--sweep", action="store_true")
    args = ap.parse_args()
    prm = {"lam": LAM, "alpha": ALPHA, "beta": BETA, "v0": V0, "kappa": KAPPA}

    real_sig, real_sat, real_evt, span, meta = load_real_signals(args.db)
    if real_sig:
        solo, multi = classify(real_sig.keys())
        print("真实 plays.db：%.1f 天，池子 %d 只（单人 %s | 多人 %s）"
              % (span / 24.0, len(real_sig), ",".join(solo) or "-", ",".join(multi)))
        print("去重玩家·小时 总量：" + " ".join("%s=%d" % kv for kv in sorted(meta.items(), key=lambda x: -x[1])))
        evt_total = sum(sum(hs.values()) for hs in real_evt.values())
        print("役满事件行：%d（ym 标记）" % evt_total)
        agg, met = run_battery([(real_sig, real_sat, real_evt)], set(solo), span // 24, prm, seed_base=1)
        print_report("真实回放 %.1f 天（信号真实、噪声 synthetic；天数短 EV 噪声大）"
                     % (span / 24.0), met, agg, agg["org"])
        base = {g: sum(hs.values()) / max(1.0, max(hs) + 1) for g, hs in real_sig.items()}
    else:
        print("plays.db 无数据或不存在，跳过真实回放")
        base = {"spy": 1.5, "mj": 1.2, "gomoku": 0.8, "rx": 0.1, "mines": 0.3,
                "draw": 0.05, "liar": 0.5, "ddz": 0.6, "lianli": 0.2}

    solo_ids = set(g for g in base if g in SOLO_IDS)
    prepared = gen_prepared(base, args.days, args.runs, solo_ids)
    agg, met = run_battery(prepared, solo_ids, args.days, prm, seed_base=2000)
    print_report("合成战场 %d 天 × %d run（热度/强度/事件三通道）" % (args.days, args.runs), met, agg, agg["org"])

    if args.sweep:
        print("\n== 参数扫描（PASS 判定同上；目标=找全绿区） ==")
        print("%-34s %8s %8s %8s %8s %s" % ("λ/α/β/v0/κ", "做空", "狙击", "刷手", "clamp%", "判定"))
        for lam in (0.01, 0.02, 0.04):
            for alpha in (0.01, 0.02):
                for beta in (0.02, 0.04):
                    for v0 in (0.02, 0.03):
                        for kap in (1.5, 3.0):
                            p = {"lam": lam, "alpha": alpha, "beta": beta, "v0": v0, "kappa": kap}
                            a = {"hold": 0.0, "spike": 0.0, "snipe": 0.0, "farmer": 0.0}
                            mm = None
                            for i in range(6):
                                sig, sat, evt = gen_prepared(base, args.days, 1, solo_ids)[0]
                                rng = random.Random(4000 + i)
                                mkts, mm = run_signals(sig, sat, evt, solo_ids, args.days, p, rng)
                                a["hold"] += batt_buyhold(mkts, args.days)
                                a["spike"] += batt_spike_short(mkts, args.days)
                                a["snipe"] += batt_floor_snipe(mkts, args.days)
                                fmkts, _ = run_signals(sig, sat, evt, solo_ids, args.days, p,
                                                       random.Random(4000 + i), farmer=True)
                                a["farmer"] += batt_farmer(fmkts, args.days)
                            for k in a:
                                a[k] /= 6
                            ok = (a["spike"] <= TH_SNIPE and a["snipe"] <= TH_SNIPE
                                  and a["farmer"] <= TH_FARMER and mm["clamp_rate"] <= TH_CLAMP
                                  and mm["evt_max_r"] <= TH_EVT)
                            print("%-34s %7.2f%% %7.2f%% %7.2f%% %7.1f%% %s"
                                  % ("%.3f/%.3f/%.3f/%.3f/%.1f" % (lam, alpha, beta, v0, kap),
                                     a["spike"] * 100, a["snipe"] * 100, a["farmer"] * 100,
                                     mm["clamp_rate"] * 100, "PASS" if ok else "fail"))


if __name__ == "__main__":
    main()
