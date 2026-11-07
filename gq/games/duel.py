# -*- coding: utf-8 -*-
"""gq.games.duel -- 手速对决（I-04 批次 B 自 app.py 原样迁入，行为零变化）

接入：模块底部 register() 自注册；create/join 等路由 fn(h, payload)，
state_fn 自定义 GET state（gomoku/duel/spy/draw 有各自的结算/清理逻辑，
不走 ddz/mj 的 view+tick 通用形态）。
"""
import random, time, uuid
from gq.auth import pass_id
from gq.playlog import log_play
from gq.points import avatar_of, nameplate_of, add_report, check_ach, grant_daily, pass_record, st_min
from gq.registry import register
from gq.rooms import MAX_NAME, PRESENCE, alloc_code, beat, clean_game_rooms, find_player, game_rooms, is_gone, live_shared_room, prune_members, resume_player, settle_shared_room
from gq.store import LOCK, load_state, save_state
from urllib.parse import parse_qs, urlparse


def duel_finalize(room, data):
    now = time.time()
    if room["status"] != "armed":
        return
    active = [p for p in room["players"] if not is_gone(p)]
    all_in = bool(active) and all(p["token"] in room["clicks"] for p in active)
    # L-02：green 后 3s 无人点完即结算（原 6s——挂机玩家把每轮都拖满，全屋干等）。
    # 结算本身由 state 轮询懒推进触发，真人绿灯后 3s 内必然已出手。
    if not all_in and now < room["goAt"] + 3:
        return
    entries = []
    gains = {}  # token -> 本局实际入账（grant_daily 可能被每日上限砍掉）
    for p in room["players"]:
        c = room["clicks"].get(p["token"])
        arrival = int((c["t"] - room["goAt"]) * 1000) if c else None
        rt = c.get("rt") if c else None
        # 拍板口 10（2026-11-07 拍板）：延迟补偿——优先用前端本地反应时 rt
        # （绿灯到点击的本机时差，不含网络往返），远程玩家不再替 RTT 买账。
        # 只在物理可行区间收：到包时差（含上传延迟）≥ 本地反应时，留 ±120ms 抖动；
        # 不报 / 负数 / 超前太多 → 回落到包时差（构造请求伪造 rt<arrival-120 没用，
        # 伪造小 rt 绕不过这道墙以外还有 foul 与容差，与 reaction「只挡刻意作弊」同口径）
        ms = rt if (isinstance(rt, int) and not isinstance(rt, bool)
                    and 0 <= rt <= (arrival or 0) + 120) else arrival
        entries.append({"name": p["name"], "pass": p.get("pass"), "token": p["token"],
                        "ms": ms,
                        "foul": bool(c and c["t"] - room["goAt"] < 0.05)})
    fair = sorted((e for e in entries if e["ms"] is not None and not e["foul"]),
                  key=lambda e: e["ms"])
    for i, e in enumerate(fair):
        e["rank"] = i + 1
    for e in entries:
        e.setdefault("rank", None)
        rank = e["rank"]
        pts = 0
        if rank == 1:
            pts = 10
        elif rank == 2:
            pts = 6
        elif rank == 3:
            pts = 4
        elif rank:
            pts = 2
        if pts:
            granted = grant_daily(data, e["pass"], "du", 30, pts)  # 次数墙 10×3，曲线批
            if granted:
                gains[e["token"]] = gains.get(e["token"], 0) + granted
    room["_gains"] = gains  # 结算入账，view 按 token 下发 myGain，前端只在状态转换时弹一次
    for e in entries:
        if e.get("pass") and e.get("rank") and not e["foul"]:
            rec_e = pass_record(data, e["pass"])
            st_min(rec_e, "duel_best", e["ms"])
            # 拍板口 11（2026-11-07 拍板）：本周最快副榜——跨周自动清零，
            # 新手破不了生涯纪录也有周榜可上
            wk = time.strftime("%G-W%V")
            st_e = rec_e.setdefault("st", {})
            if st_e.get("duel_wk") != wk:
                st_e["duel_wk"] = wk
                st_e["duel_week_best"] = None
            st_min(rec_e, "duel_week_best", e["ms"])
    champ = next((e for e in entries if e.get("rank") == 1), None)
    if champ and champ.get("pass"):
        # 战报每人每天限一条：不然单人可开轮刷分时,首页战报流被同一个人刷满
        rec = pass_record(data, champ["pass"])
        day = time.strftime("%Y-%m-%d")
        if rec.get("du_rep") != day:
            rec["du_rep"] = day
            add_report(data, "{} 手速对决登顶（{}ms）".format(champ["name"], champ["ms"]),
                       champ.get("pass"))
    for e in entries:
        if e.get("pass"):
            check_ach(data, e["pass"], pass_record(data, e["pass"]))
    for e in entries:
        if e.get("pass"):
            log_play("duel", e["pass"], e["name"],
                     "rank%d" % e["rank"] if e.get("rank") else "noClick", e["ms"])
    room["results"] = [{"name": e["name"], "ms": e["ms"], "foul": e["foul"], "rank": e["rank"]}
                       for e in entries]
    room["status"] = "results"



def duel_view(r, code, token, data=None):
    now = time.time()
    pres = PRESENCE.setdefault(code, {})
    if token:
        beat(pres, code, token)
    prune_members(pres)
    members = pres.get("members", {})
    st = {"code": r["code"], "status": r["status"], "round": r["round"],
          "results": r.get("results"),
          "players": [{"name": p["name"], "av": avatar_of(data, p.get("pass")), "pid": p.get("pass") or None,
                       "np": nameplate_of(data, p.get("pass")), "here": p["token"] in members,
                       "left": bool(p.get("left"))} for p in r["players"]],
          "serverNow": int(now * 1000),
          "goAt": int(r["goAt"] * 1000) if r["status"] == "armed" else None}
    me = find_player(r, token) if token else None
    if me:
        clicked = token in r.get("clicks", {})
        st["you"] = {"name": me["name"], "clicked": clicked}
    if r["status"] == "results":
        st["myGain"] = (r.get("_gains") or {}).get(token, 0)
    return st



def duel_create(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    name = str(payload.get("name", "")).strip()[:MAX_NAME]
    if not name:
        h._json({"error": "先起个名字"}, 400)
        return
    with LOCK:
        data = load_state()
        rooms = game_rooms(data, "duel")
        clean_game_rooms(rooms, "duel")
        code = alloc_code(data)
        if not code:
            h._json({"error": "房间号抽不出来了，再试一次"}, 400)
            return
        token = uuid.uuid4().hex
        pid0 = pass_id(payload)
        if pid0:
            pass_record(data, pid0)["name"] = name
        rooms[code] = {"code": code, "created": time.time(), "activity": time.time(),
                       "host": token, "round": 0, "status": "lobby", "goAt": None,
                       "players": [{"token": token, "name": name, "pass": pass_id(payload)}],
                       "clicks": {}, "results": None}
        save_state(data)
    h._json({"room": code, "token": token, "state": duel_view(rooms[code], code, token, data=data)})
    return


def duel_join(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    name = str(payload.get("name", "")).strip()[:MAX_NAME]
    code = str(payload.get("room", "")).strip()
    tok = str(payload.get("token", ""))
    if not name:
        h._json({"error": "先起个名字"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "duel", code)
        if room is None:
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        me = find_player(room, tok) if tok else None
        if me:
            now = time.time()
            if not is_gone(me, now):
                if resume_player(me, room, now):
                    room["activity"] = now
                    save_state(data)
                h._json({"room": code, "token": tok, "state": duel_view(room, code, tok, data=data)})
                return
            if room["status"] == "lobby":
                room["players"] = [p for p in room["players"] if p is not me]
                save_state(data)
            else:
                h._json({"spectator": True, "room": code, "state": duel_view(room, code, None, data=data)})
                return
        # I-37（2026-11-07 用户报障）：同一通行证在一间房只占一个位——
        # 在座就还原会话（跨标签/重开页面），走掉了就清旧位落到下面的正常入座，
        # 别让同一个 pass 复制出第二个人自己跟自己玩。pass_id 验过 sig，不冒领。
        pid0 = pass_id(payload)
        _same = next((p for p in room["players"] if pid0 and p.get("pass") == pid0), None)
        if _same is not None:
            if is_gone(_same, time.time()) and room["status"] == "lobby":
                room["players"] = [p for p in room["players"] if p is not _same]
                save_state(data)
            else:
                h._json({"room": code, "token": _same["token"],
                            "state": duel_view(room, code, _same["token"], data=data)})
                return
        if room["status"] != "lobby":
            h._json({"spectator": True, "room": code, "state": duel_view(room, code, None, data=data)})
            return
        if len(room["players"]) >= 8:
            h._json({"spectator": True, "room": code, "state": duel_view(room, code, None, data=data)})
            return
        token = uuid.uuid4().hex
        pid0 = pass_id(payload)
        if pid0:
            pass_record(data, pid0)["name"] = name
        room["players"].append({"token": token, "name": name, "pass": pid0})
        room["activity"] = time.time()
        save_state(data)
        h._json({"room": code, "token": token, "state": duel_view(room, code, token, data=data)})
    return


def duel_arm(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "duel", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        if is_gone(me):
            h._json({"error": "你已经离开这局了"}, 403)
            return
        if room["status"] == "armed":
            h._json({"error": "这轮已经在跑了"}, 400)
            return
        # a new round is the safe point to drop players who left
        room["players"] = [p for p in room["players"] if not is_gone(p)]
        if len(room["players"]) < 2:
            h._json({"error": "人不够，拉一位群友进来再开（单人刷不了手速）"}, 400)
            return
        if room["host"] not in [p["token"] for p in room["players"]]:
            room["host"] = room["players"][0]["token"]
        room["round"] += 1
        room["status"] = "armed"
        room["goAt"] = time.time() + random.uniform(1.5, 4.0)
        room["clicks"] = {}
        room["results"] = None
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": duel_view(room, code, token, data=data)})
    return


def duel_click(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    rnd = payload.get("round")
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "duel", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        if is_gone(me):
            h._json({"error": "你已经离开这局了"}, 403)
            return
        if room["status"] != "armed" or rnd != room["round"]:
            h._json({"error": "这一轮已经结束了"}, 400)
            return
        if token not in room["clicks"]:
            # 拍板口 10：前端上报的本地反应时 rt 要落库——finalize 靠它做延迟补偿。
            # 原来只存 t 不存 rt → finalize 读到的 rt 恒 None → 补偿链整条是死代码
            rt_raw = payload.get("rt")
            rt = int(rt_raw) if isinstance(rt_raw, (int, float)) and not isinstance(rt_raw, bool) and rt_raw >= 0 else None
            room["clicks"][token] = {"t": time.time(), "rt": rt}
        before = room["status"]
        duel_finalize(room, data)
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": duel_view(room, code, token, data=data)})
    return


def duel_state(h):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    qs = parse_qs(urlparse(h.path).query)
    code, token = qs.get("room", [""])[0], qs.get("token", [""])[0]
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "duel", code)
        if room is None:
            PRESENCE.pop(code, None)
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        me = find_player(room, token) if token else None
        now = time.time()
        settled = settle_shared_room(data, "duel", room, code, now)
        resumed = bool(me and resume_player(me, room, now))
        before = room["status"]
        duel_finalize(room, data)
        if room["status"] != before or resumed or settled:
            save_state(data)
        h._json({"state": duel_view(room, code, token, data=data)})
    return


_routes = {"create": duel_create, "join": duel_join, "arm": duel_arm, "click": duel_click}


# ---------- 段位（I-04 批次 C 自 gq/points.py 随游戏迁入） ----------
DUEL_TIERS = ((150, "闪电附体"), (200, "手速惊人"), (250, "人类标准"), (350, "反射弧偏长"), (420, "慢羊羊本人"))

def duel_tier(best):
    if best is None:
        return "还没开过手"
    for th, name in DUEL_TIERS:
        if best <= th:
            return name
    return "肉眼可见的慢"

register("duel", tier_fn=duel_tier, routes=_routes, state_fn=duel_state, room_game=True)
