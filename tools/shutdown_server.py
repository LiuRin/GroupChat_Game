# -*- coding: utf-8 -*-
"""服务器侧数据表：在线峰值 / 活跃热力 / 门禁与攻击 / 逐日表。

用法：
    python tools/shutdown_server.py --root _backup/20261128/full \
        --access _backup/20261128/server/access.log \
        --monitor _backup/20261128/server/monitor.json \
        --out _backup/20261128/server/server_stats.json

口径：
- 「同时在线」没有心跳数据，用行为在线估算：同一自然小时内有过一局记录的通行证去重计数。
  只统计真实通行证（出现在 state.json 的 passes 里），测试号一律剔除。
- 另给一个更松的「瞬时并发」：任意 30 分钟滑窗内去重人数的最大值（跨整点时会比小时口径略高）。
- 门禁数据来自 access.log（只记未过门禁/进站这一跳）：303=进站成功，401=被拦（含扫描爆破）。
- 资源数据来自轻量云监控（monitor.json 为 get_monitor_data 原样落盘）。
"""
import argparse
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path


def load_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--access", required=True)
    ap.add_argument("--monitor", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--window", type=int, default=30, help="在线判定窗口（分钟）")
    ap.add_argument("--own-ip", default="",
                    help="站长自家出口 IP（显式传参，不写进代码）：它的 401 绝大多数是页面掉了门禁 cookie 在空转，不算攻击；留空 = 不过滤")
    args = ap.parse_args()

    root = Path(args.root)
    state = load_json(root / "state.json")
    passes = state.get("passes", {})

    db = sqlite3.connect(f"file:{(root / 'plays.db').as_posix()}?mode=ro", uri=True)
    rows = [r for r in db.execute("select ts, game, pid, name from plays order by ts")
            if r[2] in passes]

    def dt_of(ts):
        return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")

    # ---------------- 逐日
    daily = defaultdict(lambda: {"plays": 0, "ex_gacha": 0, "pids": set(), "by_game": Counter()})
    for ts, g, pid, name in rows:
        d = daily[ts[:10]]
        d["plays"] += 1
        d["ex_gacha"] += 1 if g != "gacha" else 0
        d["pids"].add(pid)
        d["by_game"][g] += 1

    # ---------------- 窗口峰值（全局 + 逐日）
    events = [(dt_of(r[0]), r[2]) for r in rows]
    W = timedelta(minutes=args.window)

    def sweep(evs):
        cnt = Counter()
        j = 0
        best = {"n": 0, "at": None, "who": []}
        day_best = {}
        per_day = defaultdict(list)
        for t, p in evs:
            per_day[t.date().isoformat()].append((t, p))
        for day, sub in per_day.items():
            cnt.clear()
            j = 0
            for i, (t, p) in enumerate(sub):
                cnt[p] += 1
                while sub[j][0] < t - W:
                    cnt[sub[j][1]] -= 1
                    if not cnt[sub[j][1]]:
                        del cnt[sub[j][1]]
                    j += 1
                if len(cnt) > day_best.get(day, (0, None))[0]:
                    day_best[day] = (len(cnt), t)
                if len(cnt) > best["n"]:
                    best = {"n": len(cnt), "at": t, "who": len(cnt)}
        return best, day_best

    best, day_best = sweep(events)

    # ---------------- 7x24 热力（对局数 + 小时在线人数）
    heat = [[0] * 24 for _ in range(7)]
    heat_online = [[0] * 24 for _ in range(7)]
    online_by_dayhour = defaultdict(set)
    for ts, g, pid, name in rows:
        t = dt_of(ts)
        heat[t.weekday()][t.hour] += 1
        online_by_dayhour[(t.date(), t.hour)].add(pid)
    hour_online = {}   # (date, hour) -> 人数
    for (d, h), s in online_by_dayhour.items():
        hour_online[(d.isoformat(), h)] = len(s)
        heat_online[d.weekday()][h] = max(heat_online[d.weekday()][h], len(s))
    peak_hours = sorted(hour_online.items(), key=lambda kv: -kv[1])[:8]
    # 钟点累计：某钟点在所有日期上的人次总和（每个自然小时记一次在场）
    hour_sum = [0] * 24
    for (_d, h), n in hour_online.items():
        hour_sum[h] += n
    top_clock = sorted(((h, v) for h, v in enumerate(hour_sum) if v), key=lambda kv: -kv[1])[:6]

    # 小时口径的逐日在线峰值（海报主口径）
    day_peak = defaultdict(lambda: (0, ""))
    for (d, h), n in hour_online.items():
        if n > day_peak[d][0]:
            day_peak[d] = (n, f"{h:02d}:00")

    heat_online_max = [v[0] for v in day_peak.values()]

    # ---------------- 门禁
    acc = []
    with open(args.access, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                acc.append(json.loads(ln))
            except ValueError:
                pass
    # 401 要分两类：站内页面自己的轮询（/api/state + /api/rooms 一对，每 10 秒一发）
    # 与真正的外来请求。不分类会把「自己标签页空转」算成攻击——11-09 那条 1249 的柱子
    # 就是站长自己的页面在刷（1189/1249）。
    POLL_PATHS = ("/api/state", "/api/rooms", "/api/stocks/state")
    def is_poll(path):
        return path.split("?")[0].startswith(POLL_PATHS)

    gate = defaultdict(lambda: {"ok": 0, "blocked": 0, "poll": 0, "ext": 0, "ips": set()})
    ip_block = Counter()
    ip_ok = Counter()
    for r in acc:
        d = gate[r["t"][:10]]
        if r.get("st") == 303:
            d["ok"] += 1
            d["ips"].add(r["ip"])
            ip_ok[r["ip"]] += 1
        else:
            d["blocked"] += 1
            if is_poll(r["path"]):
                d["poll"] += 1
            else:
                d["ext"] += 1
            if r["ip"] != args.own_ip:
                ip_block[r["ip"]] += 1

    # ---------------- 合并逐日表
    days = sorted(set(daily) | set(gate) | set(day_peak) | set(day_best))
    table = []
    for d in days:
        g = gate.get(d, {"ok": 0, "blocked": 0, "ips": set()})
        dv = daily.get(d, {"plays": 0, "ex_gacha": 0, "pids": set()})
        table.append({
            "date": d,
            "plays": dv["plays"],
            "ex_gacha": dv["ex_gacha"],
            "dau": len(dv["pids"]),
            "peak_online": day_peak.get(d, (0, ""))[0],
            "peak_at": day_peak.get(d, (0, ""))[1],
            "burst30": day_best.get(d, (0, None))[0],
            "gate_ok": g["ok"],
            "gate_blocked": g["blocked"],
            "gate_poll": g["poll"],
            "gate_ext": g["ext"],
        })

    monitor = load_json(args.monitor)
    top_peak = max(day_peak.items(), key=lambda kv: kv[1][0]) if day_peak else ("", (0, ""))
    out = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window_minutes": args.window,
        "totals": {
            "plays_real": len(rows),
            "players": len({r[2] for r in rows}),
            "peak_online": top_peak[1][0],
            "peak_at": f"{top_peak[0]} {top_peak[1][1]}",
            "burst30": best["n"],
            "burst30_at": best["at"].strftime("%Y-%m-%d %H:%M") if best["at"] else "",
            "gate_ok": sum(v["ok"] for v in gate.values()),
            "gate_blocked": sum(v["blocked"] for v in gate.values()),
            "gate_ips": len(ip_ok),
            "attack_ips": len(ip_block),
            "gate_poll": sum(v["poll"] for v in gate.values()),
            "gate_poll_own": sum(1 for r in acc
                                 if r.get("st") != 303 and is_poll(r["path"]) and r["ip"] == args.own_ip),
            "gate_ext": sum(v["ext"] for v in gate.values()),
            "own_ip": args.own_ip,
        },
        "daily": table,
        "heat_plays": heat,
        "heat_online": heat_online,
        "peak_hours": [{"date": d, "hour": h, "n": n} for (d, h), n in peak_hours],
        "hour_sum": hour_sum,
        "top_clock": [{"hour": h, "n": v} for h, v in top_clock],
        "empty_days": [d["date"] for d in table if d["plays"] == 0],
        "days_ge5": sum(1 for v in heat_online_max if v >= 5),
        "top_blocked_ips": ip_block.most_common(8),
        "monitor": monitor,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    csv_path = Path(args.out).with_suffix(".csv")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(table[0].keys()))
        w.writeheader()
        w.writerows(table)

    print(f"[shutdown_server] {len(rows)} 局 / {len(table)} 天 → {args.out}")
    print(f"峰值同时在线（小时口径）: {out['totals']['peak_online']} 人 @ {out['totals']['peak_at']}")
    print(f"瞬时并发（{args.window} 分钟滑窗）: {out['totals']['burst30']} 人 @ {out['totals']['burst30_at']}")
    print(f"门禁: 进站 {out['totals']['gate_ok']} / 拦截 {out['totals']['gate_blocked']}")
    for r in table:
        print(r["date"], f"局{r['plays']:>5}", f"人{r['dau']:>3}", f"峰值{r['peak_online']:>3}", f"拦{r['gate_blocked']:>5}")


if __name__ == "__main__":
    main()
