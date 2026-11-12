#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""月度活动报表 —— 下架前做统计用（只读，不改任何数据）

数据源两件，都在项目根：
  plays.db    每局流水（gq/playlog.py 写，列：id ts game pid name result score extra）
  state.json  账号 / 通行证 / 积分 / 图鉴 / 留言

用法（标准库即可，不需要 miniconda；本机和服务器都能跑）：
  python tools/monthly_report.py
  python tools/monthly_report.py --top 30
  python tools/monthly_report.py --csv _backup/report-202612       # 同时导出 CSV
  python tools/monthly_report.py --since 2026-11-04 --until 2026-12-05

服务器上直接用（默认路径就是 /opt/group_quiz 下那两个文件）：
  /opt/miniconda3/bin/python /opt/group_quiz/tools/monthly_report.py --csv /tmp/report

口径说明（统计前先认这三条，不然数字会打架）：
  1. **一个人 = 一个 pid**（通行证 id）。`name` 是展示名、能改，不能当主键。
  2. **注册用户** = `state.json` 里 users 的 `pass` 指向该 pid；其余是游客通行证。
  3. **胜场**只认 `result` 取值为 win / hit / rank1 的记录（各游戏 log_play 的约定）。
"""
import argparse
import csv
import json
import os
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 稳定的人标识：pid 优先；早期记录可能没 pid，退化成 name 前缀区分
WHO = "COALESCE(NULLIF(pid,''), 'n:' || name)"
WIN = "result IN ('win','hit','rank1')"


def open_db(path):
    if not os.path.exists(path):
        sys.exit("找不到游玩日志：%s（还没人玩过，或路径不对）" % path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA query_only=1")          # 只读，绝不写线上库
    return conn


def load_state(path):
    """返回 (users, passes, messages)；文件不在就当空，报表其余部分照出。"""
    if not os.path.exists(path):
        print("（提示：没找到 %s，积分/图鉴/注册标记部分会跳过）" % path)
        return {}, {}, []
    with open(path, encoding="utf-8") as fh:
        st = json.load(fh)
    return st.get("users") or {}, st.get("passes") or {}, st.get("messages") or []


def table(title, head, rows, widths):
    print("\n== %s ==" % title)
    if not rows:
        print("  （无数据）")
        return
    print("  " + "".join(str(h).ljust(w) for h, w in zip(head, widths)))
    for r in rows:
        print("  " + "".join(str(c).ljust(w) for c, w in zip(r, widths)))


def dump_csv(folder, name, head, body):
    with open(os.path.join(folder, name), "w", newline="", encoding="utf-8-sig") as fh:
        wr = csv.writer(fh)
        wr.writerow(head)
        wr.writerows(body)


def main():
    ap = argparse.ArgumentParser(description="月度活动报表（只读）")
    ap.add_argument("--db", default=os.path.join(ROOT, "plays.db"))
    ap.add_argument("--state", default=os.path.join(ROOT, "state.json"))
    ap.add_argument("--top", type=int, default=20, help="榜单取前 N 名，默认 20")
    ap.add_argument("--since", help="起始日期 YYYY-MM-DD（含当天）")
    ap.add_argument("--until", help="结束日期 YYYY-MM-DD（含当天）")
    ap.add_argument("--csv", help="导出 CSV 到该目录（不存在会自动建）")
    ap.add_argument("--exclude-bots", action="store_true",
                    help="排除没 pid 的记录和 AI 代打/AI 补位记录（名字以 AI· 开头）")
    a = ap.parse_args()

    where, args, scope = [], [], "全部"
    if a.since:
        where.append("ts >= ?")
        args.append(a.since + " 00:00:00")
    if a.until:
        where.append("ts <= ?")
        args.append(a.until + " 23:59:59")
    if a.exclude_bots:
        # AI 代打（mj_ai）与早埋点可能没带 pid：这些不是真人，算人数会虚高
        where.append("pid IS NOT NULL AND pid != '' AND name NOT LIKE 'AI·%'")
    if a.since or a.until:
        scope = "%s ~ %s" % (a.since or "起", a.until or "今")
    W = (" WHERE " + " AND ".join(where)) if where else ""

    conn = open_db(a.db)
    users, passes, messages = load_state(a.state)
    reg = {u.get("pass"): uid for uid, u in users.items() if u.get("pass")}

    # 留言板：主楼与评论都记 pid，分开数
    msg_n, cmt_n = {}, {}
    for m in messages:
        if m.get("pid"):
            msg_n[m["pid"]] = msg_n.get(m["pid"], 0) + 1
        for c in m.get("comments") or []:
            if c.get("pid"):
                cmt_n[c["pid"]] = cmt_n.get(c["pid"], 0) + 1

    print("月度活动报表 · 统计范围：%s" % scope)
    print("数据源：%s（%.1f KB）、%s" % (a.db, os.path.getsize(a.db) / 1024.0, a.state))

    def ident(pid):
        return "注册" if (pid and pid in reg) else ("游客" if pid else "无pid")

    # ---- 1. 总览 ----
    total, people, first, last = conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT %s), MIN(ts), MAX(ts) FROM plays%s" % (WHO, W), args
    ).fetchone()
    days = conn.execute("SELECT COUNT(DISTINCT substr(ts,1,10)) FROM plays%s" % W, args).fetchone()[0]
    print("\n== 总览 ==")
    print("  总对局 %d 局 / 参与 %d 人 / 覆盖 %d 天 / %s ~ %s"
          % (total, people or 0, days, first or "-", last or "-"))
    print("  注册账号 %d 个（%d 个通行证绑在上面）、通行证合计 %d 个"
          % (len(users), len(reg), len(passes)))
    if total:
        print("  人均 %.1f 局；活跃日均 %.1f 局" % (total / max(people or 1, 1), total / max(days, 1)))

    # ---- 2. 按游戏 ----
    by_game = conn.execute(
        "SELECT game, COUNT(*), COUNT(DISTINCT %s), SUM(CASE WHEN %s THEN 1 ELSE 0 END), MAX(ts)"
        " FROM plays%s GROUP BY game ORDER BY 2 DESC" % (WHO, WIN, W), args
    ).fetchall()
    table("按游戏", ["游戏", "局数", "人数", "胜场记", "最近一局"], by_game, (14, 8, 8, 8, 20))

    # ---- 3. 玩家榜 ----
    players = conn.execute(
        "SELECT %s AS k, MAX(name), MAX(pid), COUNT(*), COUNT(DISTINCT game),"
        " SUM(CASE WHEN %s THEN 1 ELSE 0 END), MIN(ts), MAX(ts)"
        " FROM plays%s GROUP BY k ORDER BY 4 DESC LIMIT ?" % (WHO, WIN, W),
        args + [a.top]
    ).fetchall()
    p_rows, p_csv = [], []
    for _k, name, pid, n, games, wins, t0, t1 in players:
        wins = wins or 0
        p_rows.append((str(name or "-")[:12], n, games, wins, ident(pid), str(t0)[:10], str(t1)[:10]))
        p_csv.append((name or "-", n, games, wins, ident(pid), t0, t1))
    table("玩家榜（按局数）", ["名字", "局数", "玩过几种", "胜", "身份", "首次", "最近"],
          p_rows, (14, 7, 10, 5, 7, 12, 12))

    # ---- 4. 每日活跃 ----
    daily = conn.execute(
        "SELECT substr(ts,1,10) d, COUNT(*), COUNT(DISTINCT %s) FROM plays%s GROUP BY d ORDER BY d"
        % (WHO, W), args
    ).fetchall()
    table("每日活跃", ["日期", "局数", "人数"], daily, (14, 8, 8))

    # ---- 5. 积分 / 图鉴 / 留言（state.json 快照） ----
    s_rows, s_csv = [], []
    if passes:
        rank = sorted(passes.items(), key=lambda kv: kv[1].get("pts") or 0, reverse=True)[:a.top]
        for pid, p in rank:
            social = msg_n.get(pid, 0) + cmt_n.get(pid, 0)
            s_rows.append((str(p.get("name") or "-")[:12], p.get("pts") or 0,
                           len(p.get("owned") or []), ident(pid), social,
                           str(p.get("lastVisit") or "-")[:10]))
            s_csv.append((p.get("name") or "-", p.get("pts") or 0, len(p.get("owned") or []),
                          ident(pid), social, p.get("lastVisit") or "-"))
        table("积分榜（state.json 快照）", ["名字", "积分", "图鉴", "身份", "留言+评", "最后访问"],
              s_rows, (14, 8, 6, 7, 11, 12))
        print("  * 图鉴数 = 该通行证 owned 长度；留言+评 = 主楼 + 评论条数")
        print("  * state.json 快照时间：%s"
              % time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(a.state))))

    # ---- 6. 导出 CSV ----
    if a.csv:
        os.makedirs(a.csv, exist_ok=True)
        dump_csv(a.csv, "by_game.csv", ["游戏", "局数", "人数", "胜场记", "最近一局"], by_game)
        dump_csv(a.csv, "players.csv", ["名字", "局数", "玩过几种", "胜", "身份", "首次", "最近"], p_csv)
        dump_csv(a.csv, "daily.csv", ["日期", "局数", "人数"], daily)
        if s_csv:
            dump_csv(a.csv, "passes.csv", ["名字", "积分", "图鉴", "身份", "留言+评", "最后访问"], s_csv)
        print("\nCSV 已导出：%s（utf-8-sig，Excel 直接打开不乱码）" % os.path.abspath(a.csv))

    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
