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
  python3 ops.py farm-refund             停服退款农场全部地块冻结本金
  python3 ops.py plays [天数]            游玩日志统计（读 plays.db，只读，服务运行中随时可看）
  python3 ops.py hands [天数] [--ym]     麻将牌谱（--ym 只看役满级炸裂局）
  python3 ops.py honor <uid|pid|名字> [--color amber|violet|mint|sky|rose]
                          [--pre star|spark|crown|fire|flask|heart|leaf|note|gear|flag]
                          [--post 同上] [--title 称号(≤8字)] [--clear]
                                         荣誉表标识（名字颜色/前后缀/称号，后台专属）
  python3 ops.py honor --list            列出所有带荣誉标识的人

铁律：grant/resetpw/recheck/honor 写命令必须先停服，跑完再启动。
写命令先取得与服务相同的独占锁，服务仍运行时拒绝，避免整份写盘冲掉其它更新。
honor --live 已停用；show/top/scan/plays/hands/honor --list/maint list 只读可在线查看。
**maint 已在线化（2026-11-16）**：读写 data/flags.json，不再写 state、不再停服，
服务运行中随时可执行，≤1 秒生效（详见 cmd_maint 与 docs/OPS.md 待更新注记）。

设计说明：直接 import app 复用 load_state / save_state / hash_pw，
哈希方案和数据格式永远跟主程序一致，不会造出第二种格式。
"""
import json
import os
import sys
from collections import Counter

try:  # Windows 控制台是 GBK：打印荣誉符号（✦♛⚡…）会 UnicodeEncodeError，转义输出不炸
    sys.stdout.reconfigure(errors="backslashreplace")
except Exception:
    pass

import app
from gq import flags
from gq.economy import record as economy_record
from gq.points import HONOR_COLORS, HONOR_SYMBOLS, honor_text, set_honor
from gq.store import acquire_state_lock, release_state_lock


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
    economy_record(data, 'admin', Issued=max(n, 0), Recovered=max(-n, 0))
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
    """维护开关（2026-11-16 在线化）：读写 data/flags.json，**不再停服、不再抢 state 锁**。

    用法：maint <game> on [原因] [--hard] | off | list。
      - 默认 entry（计划更新）：只拦「进入 / 开新局」，进行中的局可以打完；
        开完维护、等这些局结束再重启，玩家不受影响；
      - --hard（紧急止血）：整局全拦，连进行中的轮询/动作也 503。
    白名单从注册表自动派生（GAMES ∪ ROOM_GAMES），新游戏注册即可维护。
    写入走 app.write_flags_file（tmp + os.replace 原子替换），服务 ≤1 秒内生效。

    data 参数仅为调度签名统一保留，本命令不再读写账本。
    """
    game = args[0] if args else ""
    action = args[1] if len(args) > 1 else ""
    hard = "--hard" in args[2:]
    rest = [a for a in args[2:] if a not in ("--hard", "--entry")]
    reason = " ".join(rest)
    known = sorted(set(app.GAMES) | set(app.ROOM_GAMES))
    if action == "list" or not game or game == "list":
        mt = flags.load_flags().get("maintenance", {})
        on = [(g, v.get("reason", ""), v.get("mode") or "hard")
              for g, v in sorted(mt.items()) if v.get("on")]
        if on:
            for g, r, mode in on:
                print("  {} : {}（{}）".format(
                    g, r, "全拦" if mode == "hard" else "只拦进入/开新局"))
        else:
            print("  (无维护中的游戏)")
        return 0
    if action not in ("on", "off"):
        print("用法: python ops.py maint <game> on [原因] [--hard] | off | list")
        return 2
    if action == "on":
        if game not in known:
            print("未知游戏: " + game + "（可选: " + " ".join(known) + "）")
            return 2
        fl = flags.load_flags()
        mt = dict(fl.get("maintenance") or {})
        mode = "hard" if hard else "entry"
        mt[game] = {"on": True, "reason": reason or "维护中", "mode": mode}
        app.write_flags_file(mt, fl.get("features") or {})
        print("  {} 维护中（{}）: {}（在线生效，无需停服）".format(
            game, "全拦" if mode == "hard" else "只拦进入/开新局", mt[game]["reason"]))
        return 0
    if action == "off":
        fl = flags.load_flags()
        mt = dict(fl.get("maintenance") or {})
        ent = mt.get(game)
        if not (ent and ent.get("on")):
            print("  {} 不在维护列表".format(game))
            return 0
        ent["on"] = False
        mt[game] = ent
        app.write_flags_file(mt, fl.get("features") or {})
        # 半迁移自愈提示：启动迁移若曾「写 flags 成功、清 state 失败」，state 里的旧
        # 标记在下次启动重迁移前仍会兜底生效——这里只提醒，不写 state（不许碰锁）。
        old = (data.get("maintenance") or {}).get(game) if isinstance(data.get("maintenance"), dict) else None
        if old and old.get("on"):
            print("  {} 维护结束（注意：state.maintenance 里仍有旧标记，重启服务重迁移前它会继续兜底生效）".format(game))
        else:
            print("  {} 维护结束".format(game))
        return 0


def cmd_active(data, args):
    """只读：列出还没结束的局/会话，用于「开维护 → 等这局打完 → 重启」。

    数据来源是落盘 state（房间 + rogue/gomokuai 单人会话）；在线心跳在内存
    PRESENCE 里，这里看不到「人是否还在页面」，只说明「局还活着」。
    """
    rows = []
    for game in sorted(app.GAMES):
        try:
            rooms = app.game_rooms(data, game) or {}
        except Exception:
            rooms = {}
        if not isinstance(rooms, dict):
            continue
        live = []
        for code, room in rooms.items():
            if not isinstance(room, dict):
                continue
            if room.get("status") in ("over", "results") or room.get("phase") == "over":
                continue
            if game == "gomoku":
                n = sum(1 for k in ("black", "white") if room.get(k + "Name"))
            else:
                n = len(room.get("players") or [])
            if n:
                live.append("房 %s（%d 人）" % (code, n))
        if live:
            rows.append((game, "、".join(live)))
    for key, label in (("rogue", "肉鸽"), ("gomokuai", "五子棋人机")):
        st = data.get(key)
        sess = st.get("sessions") if isinstance(st, dict) else None
        if isinstance(sess, dict):
            n = sum(1 for s in sess.values() if isinstance(s, dict) and not s.get("over"))
            if n:
                rows.append((label, "%d 个未结束会话" % n))
    if not rows:
        print("  (没有进行中的局)")
        return 0
    for game, detail in rows:
        print("  %-10s %s" % (game, detail))
    print("  提示：只看落盘状态；在线心跳在内存，不代表人还在页面。")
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


def _honor_apply(data, key, opts, clear):
    """在 main 已取得独占锁的快照上修改荣誉，单次保存"""
    pid, rec = find_pass(data, key)
    if not rec:
        return "notfound", key, None, None, None
    name = rec.get("name") or pid
    before = honor_text(rec)
    ok, msg = set_honor(rec, clear=clear, **opts)
    if not ok:
        return "reject", pid, name, before, msg
    app.save_state(data)
    return "ok", pid, name, before, msg


def cmd_honor(data, args):
    """后台授予荣誉标识（名字颜色 / 前缀 / 后缀 / 称号）。

    用户侧接口不开放这个字段，只有这里和直接改 state.json 两条路 —— 这就是
    「只有后台改数据才能有」的口径。

    按停服→取得独占锁→修改→起服的顺序执行；--list 在线只读。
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
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--clear":
            clear = True
            i += 1
            continue
        if a == "--live":
            print("--live 已停用：整份写盘会丢失并发更新，请停服后去掉 --live 再执行")
            return 2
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

    status, pid, name, before, msg = _honor_apply(data, key, opts, clear)
    if status == "notfound":
        print("没找到：%s" % key)
        return 1
    if status == "reject":
        print(msg)
        return 2
    _, rec = find_pass(data, key)
    print("%s（%s）荣誉：%s -> %s" % (name, pid, before, honor_text(rec) if rec else "(空)"))
    print(msg)
    return 0


def cmd_farm_refund(data, args):
    """停服后按地块冻结本金退款，重复执行不会重复退款。"""
    if args:
        print("用法：python ops.py farm-refund")
        return 2
    from gq.games.farm_core import _add_metrics
    from gq.store import today
    import time
    farm = data.setdefault('farm', {})
    count = total = 0
    now = int(time.time())
    day = today()
    for pid, plots in farm.get('plots', {}).items():
        for index, plot in enumerate(plots):
            if plot['Crop'] is None:
                continue
            cost = plot['Cost']
            data['passes'][pid]['pts'] += cost
            economy_record(data, 'farm', day, Released=cost)
            plots[index] = {'Version': plot['Version'] + 1, 'Crop': None}
            _add_metrics(data, pid, day, RedeemedCost=cost, RedeemCount=1)
            log = farm.setdefault('logs', {}).setdefault(pid, [])
            log.append({'Time': now, 'Kind': 'refund', 'Plot': index, 'Cost': cost})
            del log[:-20]
            count += 1
            total += cost
    if count:
        app.save_state(data)
    print('已退款 %d 块地，共 %d 积分' % (count, total))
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
    "active": (cmd_active, 0),
    "farm-refund": (cmd_farm_refund, 0),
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
    cmd = argv[0]
    writes = (cmd in ("grant", "resetpw", "recheck", "farm-refund")
              or (cmd == "honor" and args[0] not in ("--list", "list")))
    # maint 已在线化（2026-11-16）：读写 data/flags.json，不再写 state、不再抢
    # 独占锁——服务运行中随时可执行（旧铁律「maint 要停服」作废）。
    if writes and not acquire_state_lock():
        print("账本正在由服务或其它运维命令使用，请先停服，完成修改后再启动")
        return 3
    try:
        data = app.load_state()
        return fn(data, args)
    finally:
        if writes:
            release_state_lock()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
