# -*- coding: utf-8 -*-
"""gq.games.duel -- 手速对决（I-04 批次 B 自 app.py 原样迁入，行为零变化）

接入：模块底部 register() 自注册；create/join 等路由 fn(h, payload)，
state_fn 自定义 GET state（gomoku/duel/spy/draw 有各自的结算/清理逻辑，
不走 ddz/mj 的 view+tick 通用形态）。
"""
import random, time, uuid
from gq.auth import pass_id
from gq.playlog import log_play
from gq.points import avatar_of, nameplate_of, honor_of, add_report, check_ach, grant_daily, pass_record, st_min
from gq.registry import register
from gq.rooms import MAX_NAME, PRESENCE, alloc_code, beat, clean_game_rooms, ensure_host, find_player, game_rooms, is_gone, live_shared_room, prune_members, resume_player, settle_shared_room
from gq.store import LOCK, load_state, save_state
from urllib.parse import parse_qs, urlparse

DUEL_PLAYER_MAX = 8


def duel_finalize(room, data):
    """结算一轮：全员点完 / 绿灯后 3s 超时即定名次、发分、写战报。

    由 duel_click 与 duel_state 在 `with LOCK` 内调用（会改 room 和 data），自己不落盘，
    save_state 归调用方；status 不是 armed 时是幂等空操作，所以两条路径都调它也不会重结。
    """
    now = time.time()
    if room["status"] != "armed":
        return
    active = [p for p in room["players"] if not is_gone(p)]
    # 判「都点完了」只看还在座的人：彻底离场的幽灵点不了，算进来每轮都会被拖满 3s 超时
    all_in = bool(active) and all(p["token"] in room["clicks"] for p in active)
    # L-02：green 后 3s 无人点完即结算（原 6s——挂机玩家把每轮都拖满，全屋干等）。
    # 结算本身由 state 轮询懒推进触发，真人绿灯后 3s 内必然已出手。
    if not all_in and now < room["goAt"] + 3:
        return
    entries = []
    gains = {}  # token -> 本局实际入账（grant_daily 可能被每日上限砍掉后改发辛苦分）
    hards = {}
    for p in room["players"]:
        c = room["clicks"].get(p["token"])
        # 到包口径：服务端收到点击的时刻 - 绿灯时刻，含上传延迟；只在 rt 不可信时拿它兜底
        arrival = int((c["t"] - room["goAt"]) * 1000) if c else None
        rt = c.get("rt") if c else None
        # 拍板口 10（2026-11-07 拍板）：延迟补偿——优先用前端本地反应时 rt
        # （绿灯到点击的本机时差，不含网络往返），远程玩家不再替 RTT 买账。
        # 只在物理可行区间收：到包时差（含上传延迟）≥ 本地反应时，留 ±120ms 抖动；
        # 下限 50ms（人类反应不可能 <50ms，rt=0 只能是伪造——复核 agent 发现段位可刷到 0ms）
        use_rt = (isinstance(rt, int) and not isinstance(rt, bool)
                  and 50 <= rt <= (arrival or 0) + 120)
        ms = rt if use_rt else arrival
        # 口径标记：history 里同一字段混存过两种值——补偿上线前的老纪录是「到包值」
        # （arrival，含上传延迟），上线后是本地反应时（rt，不含网络）；没有这个标记
        # 前端就无法把两者区分开，只能看到一个突然变快的榜。
        entries.append({"name": p["name"], "pass": p.get("pass"), "token": p["token"],
                        "ms": ms, "cal": "rt" if use_rt else "arrival",
                        "foul": bool(c and c["t"] - room["goAt"] < 0.05)})
    # 名次只在「有时长且没抢跑」的人之间排；未点 / 犯规者 rank=None，照旧进 results
    # （前端要显示「没点」，所以不能把人从列表里删掉）
    fair = sorted((e for e in entries if e["ms"] is not None and not e["foul"]),
                  key=lambda e: e["ms"])
    for i, e in enumerate(fair):
        e["rank"] = i + 1
    for e in entries:
        e.setdefault("rank", None)
        rank = e["rank"]
        # 10/6/4/2 是**名义**分：实发由 grant_daily 的次数墙 + 收益曲线决定，可能为 0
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
            flag = {}
            granted = grant_daily(data, e["pass"], "du", 30, pts, out=flag)  # 次数墙 10×3，曲线批
            if granted:
                gains[e["token"]] = gains.get(e["token"], 0) + granted
                if flag.get("hardship"):
                    hards[e["token"]] = True
    room["_gains"] = gains  # 结算入账，view 按 token 下发 myGain，前端只在状态转换时弹一次
    room["_hardship"] = hards
    for e in entries:
        if e.get("pass") and e.get("rank") and not e["foul"]:
            rec_e = pass_record(data, e["pass"])
            st_e = rec_e.setdefault("st", {})
            prev = st_e.get("duel_best")
            st_min(rec_e, "duel_best", e["ms"])
            # 只在这条纪录真被刷新时改口径标记：老玩家原有的 arrival 纪录不动、不清空。
            if prev is None or e["ms"] < prev:
                st_e["duel_best_cal"] = e["cal"]
            # rt 口径单独留一份（老纪录无法换算：到包值里混着每次不定的上传延迟，
            # 服务端没有逐次延迟数据，硬减一个常数只会造假纪录）。
            if e["cal"] == "rt":
                st_min(rec_e, "duel_best_rt", e["ms"])
            # 拍板口 11（2026-11-07 拍板）：本周最快副榜——跨周自动清零，
            # 新手破不了生涯纪录也有周榜可上
            # `%G-W%V` 是 ISO 年 + ISO 周（跨年按周算，别改成 `%Y`）：周榜只在换周时清零，
            # 否则新手永远追不上老玩家的生涯纪录
            wk = time.strftime("%G-W%V")
            if st_e.get("duel_wk") != wk:
                st_e["duel_wk"] = wk
                st_e["duel_week_best"] = None
                st_e["duel_week_best_cal"] = None
                st_e["duel_week_best_rt"] = None
            prev_w = st_e.get("duel_week_best")
            st_min(rec_e, "duel_week_best", e["ms"])
            if prev_w is None or e["ms"] < prev_w:
                st_e["duel_week_best_cal"] = e["cal"]
            if e["cal"] == "rt":
                st_min(rec_e, "duel_week_best_rt", e["ms"])
    # 战报只是 feed 文案，不带分：分和纪录在上面已经写完，别在这里补账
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
    """组装 GET state 的响应体：座位、在线、绿灯时刻、我的点击与入账。

    读之外还有副作用：token 非空时打心跳、顺手清 PRESENCE 里过期的成员。
    """
    now = time.time()
    # PRESENCE 是 rooms.py 的纯内存心跳表，不进 state.json；下面的 here 就靠它判，
    # 而观战轮询不带 token，所以观战救不活一个没人坐的房间（TTL 回收才有意义）
    pres = PRESENCE.setdefault(code, {})
    if token:
        beat(pres, code, token)
    prune_members(pres)
    members = pres.get("members", {})
    st = {"code": r["code"], "status": r["status"], "round": r["round"],
          "results": r.get("results"),
          "players": [{"name": p["name"], "av": avatar_of(data, p.get("pass")), "pid": p.get("pass") or None,
                       "np": nameplate_of(data, p.get("pass")), "h": honor_of(data, p.get("pass")),
                       "here": p["token"] in members,
                       "left": bool(p.get("left"))} for p in r["players"]],
          "serverNow": int(now * 1000),
          "goAt": int(r["goAt"] * 1000) if r["status"] == "armed" else None}
    me = find_player(r, token) if token else None
    if me:
        clicked = token in r.get("clicks", {})
        st["you"] = {"name": me["name"], "clicked": clicked}
    # myGain 只在 results 帧出现：前端靠「有 myGain」弹一次飘字，回到 lobby 字段自然消失，
    # 不需要额外的已读标记
    if r["status"] == "results":
        st["myGain"] = (r.get("_gains") or {}).get(token, 0)
        st["myHardship"] = bool((r.get("_hardship") or {}).get(token))
    return st



def duel_create(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    name = str(payload.get("name", "")).strip()[:MAX_NAME]
    if not name:
        h._json({"error": "先起个名字"}, 400)
        return
    # 建房整段在 LOCK 内：load→改→save 中间被别的请求插队，就会互相覆盖 rooms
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
                ensure_host(room, code)   # 删行后房主键必须落到在场的人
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
                ensure_host(room, code)   # 同 pass 旧位清掉后房主补偿
                save_state(data)
            else:
                h._json({"room": code, "token": _same["token"],
                            "state": duel_view(room, code, _same["token"], data=data)})
                return
        # 非 lobby 一律只给观战：中途塞进来的人没法参与本轮，还会打乱谁该点/谁在等的判定
        if room["status"] != "lobby":
            h._json({"spectator": True, "room": code, "state": duel_view(room, code, None, data=data)})
            return
        # 座位上限 8；players 里可能还留着宽限期内的离场行，满员时掉线的人要等下一轮 arm 清理
        if len(room["players"]) >= DUEL_PLAYER_MAX:
            h._json({"spectator": True, "room": code, "state": duel_view(room, code, None, data=data)})
            return
        token = uuid.uuid4().hex
        pid0 = pass_id(payload)
        if pid0:
            pass_record(data, pid0)["name"] = name
        room["players"].append({"token": token, "name": name, "pass": pid0})
        ensure_host(room, code)   # 新座/删空后接管房主键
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
        ensure_host(room, code)   # G-03：删人后房主补偿统一入口，不抓 players[0]（可能是离场者）
        # 新一轮从这里起算，也是唯一安全的清人点：此刻还没进 armed，删行不影响任何进行中的判定
        room["round"] += 1
        room["status"] = "armed"
        # 绿灯随机 1.5-4.0s 后：要够长，让所有人下一次轮询都能拿到同一个 goAt（0 秒就绿没法同步），
        # 够短不至于干等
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
        # round 回带是幂等键：旧页面拿着上一轮的 rnd 点进来必须拒，否则会被记进这一轮成绩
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
        # 点完立刻尝试结算：最后一个点的人当场拿到 results，不用等下一次轮询
        duel_finalize(room, data)
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": duel_view(room, code, token, data=data)})
    return


def duel_state(h):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    # GET state 是最热的接口：轮询即心跳，同时顺手做三件惰性推进——回收过期房、
    # 撤销宽限期内的离开、结算到点的轮。没有后台线程，全靠这一处触发。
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
        # 只有真推进了才落盘：state 每秒被全站轮询，无条件 save 会把 state.json 写穿
        if room["status"] != before or resumed or settled:
            save_state(data)
        h._json({"state": duel_view(room, code, token, data=data)})
    return


_routes = {"create": duel_create, "join": duel_join, "arm": duel_arm, "click": duel_click}


# ---------- 段位（I-04 批次 C 自 gq/points.py 随游戏迁入） ----------
# 段位阈值（毫秒，越小越好）：表按升序排，duel_tier 取第一个满足 best <= 阈值的档
DUEL_TIERS = ((150, "闪电附体"), (200, "手速惊人"), (250, "人类标准"), (350, "反射弧偏长"), (420, "慢羊羊本人"))

def duel_tier(best):
    """按生涯最快一次（st 里的 `duel_best`，毫秒）出段位名；None = 还没开过手。"""
    if best is None:
        return "还没开过手"
    for th, name in DUEL_TIERS:
        if best <= th:
            return name
    return "肉眼可见的慢"


def duel_board_row(st, span="all"):
    """手速榜一行的纪录字段（口径标记 `*_cal`）。span=week 走本周榜。

    缺 `*_cal` 的记录一律按旧口径 arrival 解释：补偿上线前的纪录确实只有到包值，
    不能默认猜成 rt，否则界面会把「含网络延迟」的旧成绩说成本地反应时。
    """
    key = "duel_week_best" if span == "week" else "duel_best"
    ms = st.get(key)
    if ms is None:
        return None
    return {"ms": ms, "cal": st.get(key + "_cal") or "arrival"}

register("duel", tier_fn=duel_tier, routes=_routes, state_fn=duel_state, room_game=True,
         max_players=DUEL_PLAYER_MAX)
