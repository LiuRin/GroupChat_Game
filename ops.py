#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""group-quiz 管理小工具（服务器上跑，改 state.json 用）。

用法（项目根目录）:
  python3 ops.py show <uid|pid|名字>     查某人：积分 / 图鉴数 / 绑定关系
  python3 ops.py grant <uid|pid|名字> <分>  发积分（负数 = 扣）
  python3 ops.py resetpw <uid> <新密码>  重置登录密码（PBKDF2 同方案）
  python3 ops.py top [N]                 积分榜前 N（默认 10）
  python3 ops.py scan [N]                扫描者/爆破统计（读 access.log，默认近 15 条）
  python3 ops.py recheck                 补发成就：全通行证重跑 check_ach（新成就上线后用）
  python3 ops.py plays [天数]            游玩日志统计（读 plays.db，只读，服务运行中随时可看）
  python3 ops.py hands [天数] [--ym]     麻将牌谱（--ym 只看役满级炸裂局）
  python3 ops.py honor <uid|pid|名字> [--color amber|violet|mint|sky|rose]
                          [--pre star|spark|crown|fire|flask|heart|leaf|note|gear|flag]
                          [--post 同上] [--title 称号(≤8字)] [--clear] [--live]
                                         荣誉表标识（名字颜色/前后缀/称号，后台专属）
  python3 ops.py honor --list            列出所有带荣誉标识的人

铁律：show/grant/resetpw/top/recheck 必须先 systemctl stop group-quiz，跑完再 start。
服务运行时改 state.json 会被下次 save_state 覆盖（docs/RULES.md 第 5 节）。
例外：honor 加 --live 可不停服热改（写完读回确认 + 自动重试，见 cmd_honor 头注）。
scan 只读 access.log，服务运行中随时可看。

设计说明：直接 import app 复用 load_state / save_state / hash_pw，
哈希方案和数据格式永远跟主程序一致，不会造出第二种格式。
"""
import json
import os
import sys
import time
from collections import Counter

try:  # Windows 控制台是 GBK：打印荣誉符号（✦♛⚡…）会 UnicodeEncodeError，转义输出不炸
    sys.stdout.reconfigure(errors="backslashreplace")
except Exception:
    pass

import app
from gq.points import HONOR_COLORS, HONOR_SYMBOLS, honor_text, set_honor


def find_pass(data, key):
    """按 uid（大小写不敏感）/ pass id / 展示名 找 (pid, rec)，找不到返回 (None, None)。"""
    passes = data.get("passes", {})
    if key in passes:
        return key, passes[key]
    user = data.get("users", {}).get(key.lower())
    if user and user.get("pass") in passes:
        return user["pass"], passes[user["pass"]]
    for pid, rec in passes.items():
        if rec.get("name") == key:
            return pid, rec
    return None, None


def find_user(data, key):
    """按 uid（大小写不敏感）找用户记录。"""
    return data.get("users", {}).get(key.lower())


def cmd_show(data, args):
    (key,) = args
    pid, rec = find_pass(data, key)
    if not rec:
        print("没找到：%s（试 uid / pass id / 展示名）" % key)
        return 1
    linked = [u for u, v in data.get("users", {}).items() if v.get("pass") == pid]
    print("pass id : %s" % pid)
    print("名字    : %s" % (rec.get("name") or "(空)"))
    print("积分    : %s" % rec.get("pts", 0))
    print("图鉴    : %s 张" % len(rec.get("owned", [])))
    print("成就    : %s 个" % len(rec.get("ach", [])))
    print("绑定账号: %s" % (", ".join(linked) if linked else "(未注册)"))
    return 0


def cmd_grant(data, args):
    key, pts = args
    n = int(pts)
    pid, rec = find_pass(data, key)
    if not rec:
        print("没找到：%s" % key)
        return 1
    before = rec.get("pts", 0)
    rec["pts"] = before + n
    app.save_state(data)
    print("%s（%s）积分 %d -> %d（%+d）" % (rec.get("name") or pid, pid, before, rec["pts"], n))
    return 0


def cmd_resetpw(data, args):
    uid, pw = args
    user = find_user(data, uid)
    if not user:
        print("没找到账号：%s" % uid)
        return 1
    if len(pw) < 6:
        print("密码至少 6 位（跟注册接口同一规矩）")
        return 1
    salt = os.urandom(16).hex()
    user["salt"] = salt
    user["hash"] = app.hash_pw(pw, salt)
    app.save_state(data)
    print("账号 %s 密码已重置（新盐 + PBKDF2 重哈希）" % user.get("display", uid))
    return 0


def cmd_top(data, args):
    n = int(args[0]) if args else 10
    recs = sorted(data.get("passes", {}).items(),
                  key=lambda kv: kv[1].get("pts", 0), reverse=True)[:n]
    if not recs:
        print("还没有任何通行证")
        return 0
    for i, (pid, rec) in enumerate(recs, 1):
        linked = [u for u, v in data.get("users", {}).items() if v.get("pass") == pid]
        tag = ("@" + linked[0]) if linked else "(游客)"
        print("%2d. %-14s %5d 分  %2d 卡  %s" % (
            i, rec.get("name") or "(空)", rec.get("pts", 0),
            len(rec.get("owned", [])), tag))
    return 0


def cmd_maint(data, args):
    """维护开关：args = [game, action, *reason]。"""
    game = args[0] if args else ""
    action = args[1] if len(args) > 1 else ""
    reason = " ".join(args[2:]) if len(args) > 2 else ""
    if action == "list" or not game or game == "list":
        mt = data.get("maintenance", {})
        on = [(g, v.get("reason", "")) for g, v in sorted(mt.items()) if v.get("on")]
        if on:
            for g, r in on:
                print("  {} : {}".format(g, r))
        else:
            print("  (无维护中的游戏)")
        return 0
    if action not in ("on", "off"):
        print("用法: python ops.py maint <game> on|off [原因]")
        return 2
    if action == "on":
        if game not in ("gomoku", "spy", "draw", "duel", "ddz", "mj"):
            print("未知游戏: " + game + "（可选: gomoku spy draw duel ddz mj）")
            return 2
        mt = data.setdefault("maintenance", {})
        mt[game] = {"on": True, "reason": reason or "维护中"}
        app.save_state(data)
        print("  {} 维护中: {}".format(game, mt[game]["reason"]))
        return 0
    if action == "off":
        mt = data.get("maintenance", {})
        if game in mt:
            mt[game]["on"] = False
            app.save_state(data)
            print("  {} 维护结束".format(game))
        else:
            print("  {} 不在维护列表".format(game))
        return 0


def cmd_scan(data, args):
    """只读 access.log（JSONL）：谁在扫端口、试了什么、用什么 UA。"""
    n = int(args[0]) if args else 15
    files = [app.SCAN_LOG_OLD, app.SCAN_LOG]  # .1 是轮转出来的旧文件，更早
    rows = []
    for path in files:
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue  # 半行/坏行直接跳过，别让统计挂掉
    if not rows:
        print("access.log 还没有内容——要么没人来扫，要么服务刚起")
        return 0
    c_ip = Counter(r["ip"] for r in rows)
    ok_ips = {r["ip"] for r in rows if r.get("st") == 303}
    print("共 %d 条记录（%s ~ %s），%d 个不同 IP，其中 %d 个 IP 拿到过进站 cookie" % (
        len(rows), rows[0].get("t", "?"), rows[-1].get("t", "?"),
        len(c_ip), len(ok_ips)))
    print()
    print("== 来得最勤的 IP（* = 试对过口令，需警惕）==")
    for ip, cnt in c_ip.most_common(10):
        mark = " *" if ip in ok_ips else ""
        last = max(r["t"] for r in rows if r["ip"] == ip)
        print("  %-22s %5d 次  最后 %s%s" % (ip, cnt, last, mark))
    print()
    print("== UA 前 6 ==")
    for ua, cnt in Counter(r.get("ua", "-") for r in rows).most_common(6):
        print("  %5d 次  %s" % (cnt, ua[:90]))
    print()
    print("== 被探的路径前 8 ==")
    for p, cnt in Counter(r["path"].split("?")[0] for r in rows).most_common(8):
        print("  %5d 次  %s" % (cnt, p))
    print()
    print("== 最近 %d 条 ==" % n)
    for r in rows[-n:]:
        extra = (" k=%s" % r["k"]) if r.get("k") else ""
        print("  %s  %-4s %-16s %d%s  %s" % (
            r.get("t", "?"), r.get("m", "?"), r.get("ip", "?"),
            r.get("st", 0), extra[:40], r.get("ua", "-")[:60]))
    return 0


def cmd_recheck(data, args):
    """新成就上线后补发：遍历所有通行证重跑 check_ach，
    历史 rx_best / 胜场等已达标的数据直接解锁新档位（带战报播报）。"""
    hit = 0
    total = 0
    for pid, rec in data.get("passes", {}).items():
        total += 1
        before = len(rec.get("ach", []))
        news = app.check_ach(data, pid, rec)
        if news:
            hit += 1
            print("  %s 补解锁：%s" % (app.pass_display(data, pid),
                                      "、".join("「%s」" % n for n in news)))
    app.save_state(data)
    print("补发完成：扫了 %d 个通行证，%d 人解锁了新成就" % (total, hit))
    return 0


def cmd_plays(data, args):
    """游玩日志统计：只读 plays.db（WAL 连接），服务运行中随时可看。"""
    from gq.playlog import summary
    days = int(args[0]) if args and args[0].isdigit() else None
    s = summary(days=days)
    if s.get("error"):
        print("plays.db 读不了：%s" % s["error"])
        return 1
    scope = "近 %d 天" % days if days else "全部"
    if not s["total"]:
        print("plays.db 还没有记录（%s）。埋点：反应/五子棋/手速/卧底/画猜结算 + 单人游戏提交。" % scope)
        return 0
    print("== 游玩日志（%s）：共 %d 局 ==" % (scope, s["total"]))
    for game, cnt, last in s["by_game"]:
        print("  %-8s %5d 局   最后 %s" % (game, cnt, last))
    print()
    print("== 玩得最多（前 20）==")
    for game, name, cnt, wins in s["top"]:
        print("  %-8s %-14s %4d 局（胜/命中 %s）" % (game, name or "(匿名)", cnt, wins or 0))
    return 0


def cmd_hands(data, args):
    """麻将牌谱查询：读 plays.db game=mj_hand（只读，服务运行中随时可看）。
    用法：python3 ops.py hands [天数] [--ym]  （--ym = 只看役满级炸裂牌谱）"""
    import sqlite3
    from gq.playlog import DB
    nums = [a for a in args if a.lstrip("-").isdigit()]
    days = int(nums[0]) if nums else None
    ym_only = "--ym" in args
    db = DB
    if not os.path.exists(db):
        print("plays.db 还不存在（还没人打过麻将）。")
        return 0
    conn = sqlite3.connect("file:%s?mode=ro" % db.replace(os.sep, "/"), uri=True)
    where, pargs = ["game='mj_hand'"], []
    if days:
        where.append("ts >= datetime('now', 'localtime', ?)")
        pargs.append("-%d days" % days)
    if ym_only:
        where.append("extra LIKE '%\"ym\": true%'")   # json.dumps 产出 "ym": true
    rows = conn.execute(
        "SELECT ts, name, result, score, extra FROM plays WHERE "
        + " AND ".join(where) + " ORDER BY id DESC LIMIT 100", pargs).fetchall()
    total = conn.execute("SELECT COUNT(*) FROM plays WHERE game='mj_hand'").fetchone()[0]
    conn.close()
    if not rows:
        print("没有匹配的牌谱（全部 %d 行%s）。" % (total, "，役满级 0 行" if ym_only else ""))
        return 0
    print("== 麻将牌谱（%s%s，显示最近 %d 行 / 全部 %d 行）=="
          % ("近 %d 天" % days if days else "全部", "· 仅役满" if ym_only else "", len(rows), total))
    for ts, name, result, score, extra in rows:
        try:
            x = json.loads(extra) if extra else {}
        except ValueError:
            x = {}
        if result == "ryuukyoku":
            print("  %s  第%s局%s本场  流局（%s）· 听牌: %s"
                  % (ts, x.get("hand"), x.get("honba"), x.get("reason"),
                     "、".join(x.get("tenpai") or []) or "无"))
        else:
            print("  %s  第%s局%s本场  %s  %s  %s番%s符 %s点%s  %s  %s"
                  % (ts, x.get("hand"), x.get("honba"), result,
                     name or "(匿名)", x.get("han"), x.get("fu"), x.get("points"),
                     ("（铳: %s）" % x["from"]) if x.get("from") else "（自摸）",
                     x.get("tiles") or "", "、".join(x.get("yakus") or [])))
            if x.get("ym"):
                print("      ^^^ 役满级炸裂牌谱 ^^^")
    return 0


def _honor_apply(key, opts, clear, verify):
    """读 → 改 → 写；verify=True 时读回确认没被服务端的整份写盘冲掉（最多试 4 次）。

    为什么需要这个：服务每个请求都是 `load_state()` → 改 → `save_state()` 整份覆盖。
    运行中改 state 的理论风险是「它先 load 了旧副本、我们写完之后它再 save」→ 我们的
    改动被冲掉。honor 是幂等的（重写同一字段没有任何副作用），所以热改完全可行，
    只要写完 0.25 秒后读回确认一次；真撞上了就重写一遍（窗口是毫秒级的）。

    返回 (status, pid, name, before, msg)：status = ok / notfound / reject / lost。
    """
    pid = name = before = msg = None
    tries = 4 if verify else 1
    for attempt in range(tries):
        data = app.load_state()
        pid, rec = find_pass(data, key)
        if not rec:
            return "notfound", key, None, None, None
        name = rec.get("name") or pid
        before = honor_text(rec)
        ok, msg = set_honor(rec, clear=clear, **opts)
        if not ok:
            return "reject", pid, name, before, msg
        want = dict(rec.get("honor") or {})
        app.save_state(data)
        if not verify:
            return "ok", pid, name, before, msg
        time.sleep(0.25)
        _, back = find_pass(app.load_state(), key)
        if back is not None and (back.get("honor") or {}) == want:
            return "ok", pid, name, before, msg
        if attempt < tries - 1:
            time.sleep(0.2)
    return "lost", pid, name, before, msg


def cmd_honor(data, args):
    """后台授予荣誉标识（名字颜色 / 前缀 / 后缀 / 称号）。

    用户侧接口不开放这个字段，只有这里和直接改 state.json 两条路 —— 这就是
    「只有后台改数据才能有」的口径。

    `--live` = 不重启服务器直接热改（服务每请求都读盘，改完群友刷新即可看到）：
    写入后 0.25 秒读回确认，被并发写盘冲掉就自动重写，最多试 4 次。
    不带 `--live` 时按老规矩停服→改→起服（对 grant/resetpw 这类读改写仍应如此）。
    """
    if args and args[0] in ("--list", "list"):
        rows = [(pid, rec) for pid, rec in data.get("passes", {}).items() if (rec or {}).get("honor")]
        if not rows:
            print("还没有人带荣誉标识")
            return 0
        for pid, rec in sorted(rows, key=lambda kv: (kv[1].get("honor") or {}).get("t") or ""):
            print("%-14s %s  %s" % (rec.get("name") or "(空)", pid, honor_text(rec)))
        return 0

    key = args[0]
    opts = {"color": None, "pre": None, "post": None, "title": None}
    clear = False
    live = False
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--clear":
            clear = True
            i += 1
            continue
        if a == "--live":
            live = True
            i += 1
            continue
        if a.startswith("--") and "=" in a:
            k, v = a[2:].split("=", 1)
        elif a.startswith("--") and i + 1 < len(args):
            k, v = a[2:], args[i + 1]
            i += 1
        else:
            print("看不懂参数：%s（用法见文件头）" % a)
            return 2
        if k not in opts:
            print("不支持的选项：--%s（可用 color / pre / post / title / clear / live）" % k)
            return 2
        opts[k] = v
        i += 1

    status, pid, name, before, msg = _honor_apply(key, opts, clear, live)
    if status == "notfound":
        print("没找到：%s" % key)
        return 1
    if status == "reject":
        print(msg)
        return 2
    if status == "lost":
        print("%s（%s）写进去了，但 4 次都被服务端的整份写盘覆盖（竞态没抢到）。" % (name, pid))
        print("隔一秒再跑一次；或按老规矩停服后跑（去掉 --live）。")
        return 3
    _, rec = find_pass(app.load_state(), key)
    print("%s（%s）荣誉：%s -> %s" % (name, pid, before, honor_text(rec) if rec else "(空)"))
    print(msg)
    if live:
        print("已热改，服务不用重启；群友刷新页面就能看到（轮询也会自己刷到）。")
    return 0


COMMANDS = {
    "show": (cmd_show, 1),
    "grant": (cmd_grant, 2),
    "resetpw": (cmd_resetpw, 2),
    "honor": (cmd_honor, 1),
    "top": (cmd_top, 0),
    "scan": (cmd_scan, 0),
    "recheck": (cmd_recheck, 0),
    "plays": (cmd_plays, 0),
    "hands": (cmd_hands, 0),
    "maint": (cmd_maint, 1),
}


def main(argv):
    if len(argv) < 1 or argv[0] not in COMMANDS:
        print(__doc__)
        return 2
    fn, nargs = COMMANDS[argv[0]]
    args = argv[1:]
    if len(args) < nargs or (argv[0] in ("top", "scan") and args and not args[0].isdigit()):
        print("参数不对，看上面的用法")
        return 2
    data = app.load_state()
    return fn(data, args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
