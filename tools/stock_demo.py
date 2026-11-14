# -*- coding: utf-8 -*-
"""tools/stock_demo.py -- 游戏股演示数据注入（本地看效果用；**正式盘/服务器别跑**）

市场刚开张全是面值 10.00：价格要等整点桶推进 + 有游玩信号才会动。本工具造
「过去 N 小时的假游玩日志」（傍晚峰 + 几场异动）并把行情桶回拨 N 小时，下次
轮询时惰性推进一次性重放——K 线长出来、财报行出现活跃人数/异动、你的持仓和
空单浮盈亏跟着动。

用法：
  1. **先停服务**（脚本直接改 state.json / plays.db，服务开着会有写竞争）
  2. python tools/stock_demo.py             # 预览将注入的量级，不落盘
  3. python tools/stock_demo.py --apply     # 真注入（跑前自动备份到 _backup/）
  4. 启动服务 → 打开炒股页 → 强刷（Ctrl+F5）

  说明：
  - 假记录 pid 全部带 `demo-` 前缀、score 一律 NULL（不进任何分数榜单）；
    `--clean` 可随时删干净（只删这些行，不动价格）
  - 演示热度会进基线 EMA：之后两周内这些游戏的真实热度信号会被基线吃掉一部分，
    `--revert` 一键回到最近一次 --apply 之前（行情恢复、演示行清掉、
    **apply 之后你做的真实交易原样保留**）
  - 回拨只动 data["stocks"]["market"] 的桶位/历史/基线，**持仓、积分、图鉴一律不碰**
"""
import argparse
import glob
import json
import math
import os
import random
import shutil
import sqlite3
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOUR = 3600

# 每游戏基础热度（平均每小时去重玩家数）——与 stock_sim 同一套画像
BASE = {"spy": 1.6, "mj": 1.3, "gomoku": 0.9, "draw": 0.4, "duel": 0.5, "ddz": 0.6,
        "liar": 0.5, "lianli": 0.3, "rx": 0.35, "chimp": 0.2, "num": 0.15, "seq": 0.15,
        "mines": 0.35, "rogue": 0.5, "gomokuai": 0.25}
# 异动场次：(起点小时偏移(负=过去), 持续小时, 人数)——麻将连续两晚爆夜、rogue 上线冲、spy 一场
SURGES = {"mj": [(-30, 3, 7), (-6, 3, 8)],
          "rogue": [(-20, 2, 6), (-4, 2, 7)],
          "spy": [(-45, 2, 6)],
          "rx": [(-12, 2, 5)]}
PREFIX = "demo-"


def prof(hour_of_day):
    """昼夜曲线：21 点为峰，凌晨约 0.15。"""
    return 0.15 + 1.0 * math.exp(-0.5 * ((hour_of_day - 21) / 2.2) ** 2)


def ts_of(hour_bucket, minute):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(hour_bucket * HOUR + minute * 60))


def build_rows(now_b, hours, rng):
    """生成 (game, pid, ts) 演示行。返回 rows 与每游戏计数。"""
    rows = []
    per_game = {}
    for h in range(now_b - hours, now_b + 1):
        slot = h % 24
        weekend = 1.5 if time.localtime(h * HOUR).tm_wday >= 5 else 1.0
        for game, base in BASE.items():
            n = 0
            lam = base * prof(slot) * weekend / 0.66
            n += sum(1 for _ in range(int(lam) + 1) if rng.random() < lam - int(lam) + (1 if lam >= 1 else lam))
            for (off, dur, cnt) in SURGES.get(game, []):
                if now_b + off <= h < now_b + off + dur:
                    n += cnt
            for i in range(min(n, 12)):
                rows.append((game, "%s%s_%d_%d" % (PREFIX, game, h, i),
                             ts_of(h, 5 + i * 6 % 55)))
                per_game[game] = per_game.get(game, 0) + 1
    return rows, per_game


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default=os.path.join(ROOT, "state.json"))
    ap.add_argument("--db", default=os.path.join(ROOT, "plays.db"))
    ap.add_argument("--hours", type=int, default=72)
    ap.add_argument("--apply", action="store_true", help="真注入（默认只预览）")
    ap.add_argument("--clean", action="store_true", help="只删 demo- 演示行，不动行情")
    ap.add_argument("--revert", action="store_true", help="回到最近一次 --apply 之前（行情恢复+演示行清掉，保留 apply 后的真实交易）")
    args = ap.parse_args()

    now_b = int(time.time() // HOUR)

    if args.revert:
        """恢复 = state 只还原 stocks.market（积分/持仓/图鉴保持现状）+ plays 删演示行。"""
        bdir = os.path.join(ROOT, "_backup")
        cands = sorted(glob.glob(os.path.join(bdir, "state.json.bak-*-stockdemo")))
        if not cands:
            raise SystemExit("没找到 stockdemo 备份——--apply 还没跑过？")
        bak_state = cands[-1]
        tag = os.path.basename(bak_state).split("bak-")[1].rsplit("-stockdemo", 1)[0]
        with open(bak_state, encoding="utf-8") as f:
            bak = json.load(f)
        with open(args.state, encoding="utf-8") as f:
            cur = json.load(f)
        cur.setdefault("stocks", {})["market"] = bak.get("stocks", {}).get("market", {})
        tmp = args.state + ".stockdemo.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False)
        os.replace(tmp, args.state)
        c = sqlite3.connect(args.db)
        with c:
            n = c.execute("DELETE FROM plays WHERE pid LIKE ?", (PREFIX + "%",)).rowcount
        c.close()
        print("已回到 %s 的 --apply 之前：行情恢复原状（面值重新起跑）、删除 %d 行演示记录。" % (tag, n))
        print("apply 之后你做的真实交易/积分变动都保留了。启动服务强刷即可看真实数据。")
        return

    if args.clean:
        c = sqlite3.connect(args.db)
        n = c.execute("DELETE FROM plays WHERE pid LIKE ?", (PREFIX + "%",)).rowcount
        c.commit()
        c.close()
        print("已删除 %d 行演示记录（行情不动，价格会留在原地）" % n)
        return

    if not os.path.exists(args.state) or not os.path.exists(args.db):
        raise SystemExit("找不到 %s 或 %s——确认路径（服务实例的根目录）" % (args.state, args.db))

    rng = random.Random(20261114)
    rows, per_game = build_rows(now_b, args.hours, rng)

    print("== 预览 ==")
    print("回拨桶位：%d 小时（第 %d 桶起重放）" % (args.hours, now_b - args.hours))
    print("将注入游玩日志 %d 行（pid 带 %s 前缀、score=NULL 不进榜单）：" % (len(rows), PREFIX))
    for g, n in sorted(per_game.items(), key=lambda x: -x[1]):
        print("   %-10s %4d 行" % (g, n))
    print("异动场次：", {g: v for g, v in SURGES.items()})
    if not args.apply:
        print("\n预览模式，未落盘。停服务后执行：python tools/stock_demo.py --apply")
        return

    # ---- 备份（AGENTS.md：备份一律 _backup/ 带日期原因）----
    bdir = os.path.join(ROOT, "_backup")
    os.makedirs(bdir, exist_ok=True)
    tag = time.strftime("%Y%m%d-%H%M%S")
    bak_state = os.path.join(bdir, "state.json.bak-%s-stockdemo" % tag)
    bak_db = os.path.join(bdir, "plays.db.bak-%s-stockdemo" % tag)
    shutil.copy2(args.state, bak_state)
    src = sqlite3.connect(args.db)
    dst = sqlite3.connect(bak_db)
    src.backup(dst)          # sqlite backup API：连 WAL 一起安全拷
    dst.close()
    print("\n已备份：%s / %s" % (os.path.basename(bak_state), os.path.basename(bak_db)))

    # ---- 注入 plays.db ----
    with src:
        src.executemany(
            "INSERT INTO plays (ts, game, pid, name, result, score, extra)"
            " VALUES (?,?,?,?,?,?,?)",
            [(ts, g, pid, "演示", "win", None, None) for (g, pid, ts) in rows])
    src.close()

    # ---- 回拨行情桶（只动 market，持仓/积分不碰）----
    with open(args.state, encoding="utf-8") as f:
        data = json.load(f)
    mkt = data.get("stocks", {}).get("market", {})
    moved = 0
    for sid, m in mkt.items():
        m["bucket"] = now_b - args.hours
        m["hist"] = [m["price"]]
        if "bema" in m:
            m["bema"] = [1.0] * 24
            m["hema"] = 0.0
            m["anchor"] = m["price"]
            m["act"], m["base"] = 0, 1.0
        m["day"] = time.strftime("%Y-%m-%d")
        m["open"] = m["price"]
        moved += 1
    tmp = args.state + ".stockdemo.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, args.state)

    print("已回拨 %d 只股的行情桶并清空历史（重放后 K 线/基线/锚全部重新长出来）" % moved)
    print("持仓/积分/图鉴没有动。现在：启动服务 → 打开炒股页 → 强刷（Ctrl+F5）。")
    print("看够了想清理演示记录：python tools/stock_demo.py --clean")


if __name__ == "__main__":
    main()
