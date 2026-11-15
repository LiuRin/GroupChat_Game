# -*- coding: utf-8 -*-
"""gq.games.gomoku -- 五子棋（I-04 批次 B 自 app.py 原样迁入，行为零变化）

接入：模块底部 register() 自注册；create/join 等路由 fn(h, payload)，
state_fn 自定义 GET state（gomoku/duel/spy/draw 有各自的结算/清理逻辑，
不走 ddz/mj 的 view+tick 通用形态）。
"""
# 状态机：status（waiting/playing/over）× turn（black/white）；座位只有 black/white 两个。
# 其余进房的人都是观战：PRESENCE[code]["specs"] 里的内存 tag，不落 state.json。
# 心跳口径：带 token 的 GET state 就是心跳。PRESENCE 里 tk/leftT 按 token 记账（唯一真源），
# black/white/leftB/leftW 只是 room_view 按当前座位 token 派生的缓存（换边后自动指向新人）。
import math, time, uuid
from gq.auth import pass_id
from gq.playlog import log_play
from gq.points import avatar_of, nameplate_of, honor_of, add_report, check_ach, grant_daily, pass_display, pass_record, st_inc
from gq.registry import register
from gq.rooms import MAX_NAME, PRESENCE, all_taken_codes, alloc_code, room_last_seen
from gq.store import LOCK, STICKER_IDS, load_state, save_state
from urllib.parse import parse_qs, urlparse


def gomoku_rooms(data):
    """取（必要时建）data["gomoku"]["rooms"]，返回活引用；脏数据（非 dict）就地重置。

    调用方必须持 LOCK：否则 load→改→save 之间会被别的线程覆盖。"""
    store = data.setdefault("gomoku", {})
    if not isinstance(store, dict):
        store = data["gomoku"] = {}
    rooms = store.setdefault("rooms", {})
    if not isinstance(rooms, dict):
        rooms = store["rooms"] = {}
    return rooms



def gomoku_expired(room, code, now=None):
    """最后一次有效活动距今是否已超 GOMOKU_TTL；纯判断不删（删除要连带清 PRESENCE）。"""
    # room_last_seen 从 gq.rooms import（I-04 批次 A）
    return (now or time.time()) - room_last_seen(room, code) > GOMOKU_TTL



def clean_rooms(rooms):
    """就地回收：先按 TTL 删过期房，再把房数压到 MAX_ROOMS 以内（淘汰最久没活动的）。

    两处删除都要连带 PRESENCE.pop——否则内存里的心跳会留下没人认领的房号。"""
    now = time.time()
    for code in [k for k, r in rooms.items() if gomoku_expired(r, k, now)]:
        del rooms[code]
        PRESENCE.pop(code, None)
    while len(rooms) > MAX_ROOMS:
        oldest = min(rooms, key=lambda k: rooms[k].get("activity", 0))
        del rooms[oldest]
        PRESENCE.pop(oldest, None)



def live_gomoku_room(data, code):
    """取房号对应的房间；命中过期会顺手删掉并落盘（有副作用的读），返回 None。

    调用方必须持 LOCK。"""
    # lazy sweep: join/state/actions can't resurrect a room that outlived its TTL
    rooms = gomoku_rooms(data)
    room = rooms.get(code)
    if room is not None and gomoku_expired(room, code):
        del rooms[code]
        PRESENCE.pop(code, None)
        save_state(data)
        return None
    return room



def new_room(name):
    """新建一间 waiting 房：创建者占 black，white 空；board 是 15×15 的 0 矩阵，board[r][c]。"""
    now = time.time()
    return {
        "created": now, "activity": now,
        "black": uuid.uuid4().hex, "blackName": name,
        "white": None, "whiteName": "",
        "turn": "black",
        "board": [[0] * GOMOKU_N for _ in range(GOMOKU_N)],
        "last": None, "status": "waiting",
        "winner": None, "winline": None, "moves": 0,
        # I-29 一手交换（pie rule）：黑下第 1 手后白方获得换边权；swapped 记白方是否行使
        "swapOffer": False, "swapped": False,
    }



def public_room(r):
    """对外视图（对手和观战者看到的是同一份）：不含 token，只给名字、棋盘、最后一手与胜负。"""
    # tokens never leave the server; spectators read the same view
    return {
        "code": r["code"], "status": r["status"], "turn": r["turn"],
        "board": r["board"], "last": r["last"], "winner": r["winner"],
        "winline": r["winline"], "moves": r["moves"],
        "blackName": r["blackName"], "whiteName": r["whiteName"],
        "whiteIn": bool(r["white"]),
        # I-29：swapOffer=白方换边窗开着；swapped=本局已经换过边
        "swapOffer": bool(r.get("swapOffer")), "swapped": bool(r.get("swapped")),
    }



def win_line(board, r, c):
    """若 (r,c) 这手构成五连，返回连成的 5 个坐标（行优先排序后截前 5）；否则 None。

    四个方向各往两边延伸，超过 5 颗也算赢，返回的只是用于画线的前 5 个点。"""
    color = board[r][c]
    for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
        line = [[r, c]]
        for s in (1, -1):
            rr, cc = r + dr * s, c + dc * s
            while 0 <= rr < GOMOKU_N and 0 <= cc < GOMOKU_N and board[rr][cc] == color:
                line.append([rr, cc])
                rr += dr * s
                cc += dc * s
        if len(line) >= 5:
            line.sort()
            return line[:5]
    return None



def seat_takeable(room, pres, color, now):
    """该座位现在能不能被接盘：空座 / 已置 left / 心跳断超 TAKEOVER_STALE 都算能接。

    返回 bool，不修改任何状态。PRESENCE 是纯内存态，进程重启后为空 → 退化用落盘的
    activity/created 兜底，但新房头 60 秒不交座位（防止开局瞬间被人抢走）。"""
    # seats are resources: stepped-down/never-filled (state) or runaway (presence).
    # the old "white hasnt joined yet" carve-out only ever fired for a seat that a
    # player had stepped down from (spectators only exist in full rooms), and it
    # locked a stepped-down white out of taking their own seat back -- so it is gone
    seat_tok = room["black"] if color == "black" else room["white"]
    if seat_tok is None:
        return True
    # 按座位 token 查（不按颜色槽）：seat_take 会在 room_view 之外直接调用，
    # 换边后颜色槽可能还没重算，按 token 查才不会把接盘判错人
    if (pres.get("leftT") or {}).get(seat_tok):
        return True
    seen = (pres.get("tk") or {}).get(seat_tok)
    if seen is not None:
        return now - seen >= TAKEOVER_STALE
    # PRESENCE is empty after a restart: fall back to the persisted last action,
    # but never hand a fresh room's seat away in its first minute
    last = max(room.get("activity") or 0, room.get("created") or 0)
    return now - last >= TAKEOVER_STALE



def room_view(r, code, token="", data=None):
    """所有 gomoku 响应的统一视图：public_room + 在线派生字段（谁在、离开多久、观战名单、
    可接座位、聊天）。带 token 的请求在这里顺手打心跳（座位 token 或观战 tag）。"""
    # one shape for every gomoku response: public state + live presence extras.
    # an authenticated token (seat or spectator tag) doubles as heartbeat here
    now = time.time()
    pres = PRESENCE.setdefault(code, {})
    specs = pres.setdefault("specs", {})
    st = public_room(r)
    _spass = r.get("seatPass") or {}
    st["blackAv"] = avatar_of(data, _spass.get("black"))
    st["whiteAv"] = avatar_of(data, _spass.get("white"))
    # I-31②/③（B 路消费）：座位通行证 id + 佩戴中的铭牌显示名；匿名 / 未佩戴均为 None。
    # 字段口径与 duel 等 view 的 players[].pid/.np 一致（nameplate_of 下发名字而非 id）。
    st["blackPid"] = _spass.get("black") or None
    st["whitePid"] = _spass.get("white") or None
    st["blackNp"] = nameplate_of(data, _spass.get("black"))
    st["whiteNp"] = nameplate_of(data, _spass.get("white"))
    st["blackH"] = honor_of(data, _spass.get("black"))
    st["whiteH"] = honor_of(data, _spass.get("white"))
    # 心跳按 token 记（tk/leftT），颜色槽只是每轮按「当前座位 token」重算的派生缓存。
    # 换边/再来一局会交换黑/白座位：颜色槽如果自己存心跳，换完就指向上一个主人，
    # 投降守卫会读到投降者自己的心跳而放行离线对手（批 2 P2 的刷分口）。token 不随
    # 颜色变，所以任何座位调整都天然跟着人走，不需要在每个 swap 点手动搬心跳。
    tk = pres.setdefault("tk", {})
    lt = pres.setdefault("leftT", {})
    if token and token == r["black"]:
        tk[token] = now
        lt[token] = 0
        st["you"] = "black"
    elif token and token == r["white"]:
        tk[token] = now
        lt[token] = 0
        st["you"] = "white"
    elif token and token in specs:
        specs[token]["seen"] = now
        st["you"] = "spec"
    for k in [k for k, v in specs.items() if now - v.get("seen", 0) > SPEC_TTL]:
        del specs[k]
    # 换座/认领会产生新 token：不在座位上的旧 token 记账没有意义，顺手清掉防内存堆积
    for k in [k for k in tk if k not in (r["black"], r["white"])]:
        del tk[k]
    for k in [k for k in lt if k not in (r["black"], r["white"])]:
        del lt[k]
    pres["black"] = tk.get(r["black"])
    pres["white"] = tk.get(r["white"])
    pres["leftB"] = lt.get(r["black"], 0)
    pres["leftW"] = lt.get(r["white"], 0)
    st["specs"] = [v["name"] for v in specs.values()][:20]
    st["takeable"] = {"black": seat_takeable(r, pres, "black", now),
                      "white": seat_takeable(r, pres, "white", now)}
    st["chat"] = pres.get("chat", [])
    b_seen, w_seen = pres.get("black"), pres.get("white")
    # 两个「多久没心跳」的口径不同：Seen 是秒数（None = 从没打过点），Left 是离场计时（0 = 在场）
    st["blackSeen"] = int(now - b_seen) if b_seen else None
    st["whiteSeen"] = int(now - w_seen) if w_seen else None
    # ceil so a leave is visible on the very next poll, not a second later
    st["blackLeft"] = math.ceil(now - pres["leftB"]) if pres.get("leftB") else 0
    st["whiteLeft"] = math.ceil(now - pres["leftW"]) if pres.get("leftW") else 0
    return st



GOMOKU_N = 15
# GOMOKU_N 定义在使用它的函数之后：模块级常量在调用时才查，别把它挪进函数里当默认值

# lifecycle: polls are heartbeats, so a room only dies after everyone has been
# away for the TTL. gomoku keeps its board longer (turn-based, worth resuming);
# the synchronous games reclaim a dead match instead of reviving ghosts.
# （SHARED_*/PRESENCE_TTL/ROOM_ACTIVE_WINDOW/GAME_CAP/PASSIVE_GRACE/MAX_NAME
#   已随共享房基建上移 gq.rooms，见 I-04 批次 A）
GOMOKU_TTL = 3 * 3600

MAX_ROOMS = 24

# presence & chat are ephemeral: polls double as heartbeats, page-close flips a left flag.
# kept in memory only -- no reason to hit state.json every 1.5s per player
SPEC_TTL = 20        # spectator dropped from the list after this long without a poll

TAKEOVER_STALE = 60  # a seat this quiet (or left-flagged) can be taken over
# 60 秒 = 断线宽限 PASSIVE_GRACE 同值：接盘判定（seat_takeable）与 resign 的「对手不在」同口径

CHAT_MAX = 30

CHAT_COOLDOWN = 2.0

CHAT_MAXLEN = 50

# 名义分：胜 15 / 平 8 / 负 3；实际到账会被收益曲线衰减，且每日局数有 cap
GK_AWARD = {"win": 15, "draw": 8, "lose": 3}

GK_DAILY = 15   # 曲线批：次数墙 ×3，限流由递减曲线负责
# 15 = 每天最多结算 15 局：超过的局 grant_daily 返 0（战绩统计照常记）


def gomoku_create(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    name = str(payload.get("name", "")).strip()[:MAX_NAME]
    if not name:
        h._json({"error": "先起个名字"}, 400)
        return
    with LOCK:
        data = load_state()
        rooms = gomoku_rooms(data)
        clean_rooms(rooms)
        # PRESENCE also holds spy/draw/duel rooms: only drop keys that no
        # game claims, or the other games' member lists flicker offline
        live = all_taken_codes(data)
        for k in [k for k in PRESENCE if k not in live]:
            del PRESENCE[k]
        if len(rooms) >= MAX_ROOMS:
            h._json({"error": "房间满了，等一会儿再开"}, 400)
            return
        code = alloc_code(data)
        if code is None:
            h._json({"error": "房间号抽不出来了，再试一次"}, 400)
            return
        room = new_room(name)
        room["code"] = code
        pid0 = pass_id(payload)
        room["seatPass"] = {"black": pid0, "white": None}
        if pid0:
            pass_record(data, pid0)["name"] = name
        rooms[code] = room
        save_state(data)
    h._json({"room": code, "token": room["black"], "color": "black",
                "state": room_view(room, code, room["black"], data=data)})
    return


def gomoku_join(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    code = str(payload.get("room", "")).strip()
    name = str(payload.get("name", "")).strip()[:MAX_NAME]
    token = str(payload.get("token", ""))
    if not name:
        h._json({"error": "先起个名字"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_gomoku_room(data, code)
        if room is None:
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        # same token again = reconnect, hand back the old seat
        if token and token in (room["black"], room["white"]):
            color = "black" if token == room["black"] else "white"
            h._json({"room": code, "token": token, "color": color,
                        "state": room_view(room, code, token, data=data)})
            return
        # I-37（2026-11-07 用户报障）：同一通行证回房认领自己原来的座位——
        # 原逻辑只认 token，token 丢了（清缓存/换浏览器）就从对家空位进去，
        # 一个人坐两头自己和自己下。pass_id 验过 sig，按 pid 认领不冒领；
        # 旧座有人（另一标签页）也照样移交——一个通行证一间房只有一个座位。
        pid0 = pass_id(payload)
        # spec:1 = 明确「只看不下」：跳过认领，落观战位（旧座保持 left，想回来下不带 spec 即可）
        if pid0 and room["status"] != "over" and not payload.get("spec"):
            _sp = room.get("seatPass") or {}
            for _color in ("black", "white"):
                if _sp.get(_color) == pid0:
                    _tok = uuid.uuid4().hex
                    if _color == "black":
                        room["black"], room["blackName"] = _tok, name
                    else:
                        room["white"], room["whiteName"] = _tok, name
                    room.setdefault("seatPass", {})[_color] = pid0
                    # 心跳交给下面的 room_view 按新 token 记账（颜色槽那里是派生缓存）
                    if room["status"] != "over":
                        room["status"] = "playing" if (room["black"] and room["white"]) else "waiting"
                    room["activity"] = time.time()
                    save_state(data)
                    h._json({"room": code, "token": _tok, "color": _color,
                                "state": room_view(room, code, _tok, data=data)})
                    return
        # spec:1 = spectator-only join: never claim a vacant seat
        if room["white"] is None and not payload.get("spec"):
            room["white"] = uuid.uuid4().hex
            pid0 = pass_id(payload)
            room.setdefault("seatPass", {})["white"] = pid0
            # 同房重名自动加尾缀（与 rooms.py shell join 同规则），ddz「你」标记
            # 之类按 name 匹配的逻辑才不会指代不明
            if name == room.get("blackName"):
                cand = "%s·%s" % (name, (pid0 or uuid.uuid4().hex)[-4:])
                while cand == room.get("blackName"):
                    cand = "%s·%s" % (name, uuid.uuid4().hex[-4:])
                name = cand
            room["whiteName"] = name
            if pid0:
                pass_record(data, pid0)["name"] = name
            # a finished game stays finished: flipping an "over" room back
            # to playing would strand a full board with no rematch button
            if room["status"] != "over":
                # K-01：黑位可能已被 leave 清空（leave 会置 None 并回 waiting），
                # 白位入座只有两边都有人才开打；原来无脑置 playing 会让空座房间卡死。
                room["status"] = "playing" if room["black"] else "waiting"
            room["activity"] = time.time()
            save_state(data)
            h._json({"room": code, "token": room["white"], "color": "white",
                        "state": room_view(room, code, room["white"], data=data)})
            return
        # room full: spectator tag (memory-only), still named so chat works
        spec = uuid.uuid4().hex[:12]
        pres = PRESENCE.setdefault(code, {})
        pres.setdefault("specs", {})[spec] = {"name": name, "seen": time.time(),
                                              "pass": pass_id(payload)}
        h._json({"spectator": True, "room": code, "spec": spec,
                    "state": room_view(room, code, spec, data=data)})
    return


def _settle_rated(data, room, winner, report):
    """rated 胜/负结算（gomoku_move 五连终局与 I-31④ resign 投降共用）：按 seatPass
    记账发分、gk_w/gk_l、战报、成就、plays.db；返回 (胜方到账, 负方到账)。
    必须在 LOCK 内、room 已置 status=over/winner 之后调用（winline 由调用方决定）。
    积分/段位归属跟着座位走，所以 I-29 换边后（seatPass 已对调）账记给新主人，语义正确。"""
    sp = room.setdefault("seatPass", {})
    loser = "white" if winner == "black" else "black"

    def grant(pid, pts, flag):
        # 曲线批：五子棋原先自己记账发分，现改走 points 漏斗——日 15 局 cap（曲线批 ×3），
        # 到账按当日名义累计分五档衰减；次数用尽改发 1 分辛苦分（flag 标记）。
        return grant_daily(data, pid, "gk", GK_DAILY, pts, out=flag)

    wflag, lflag = {}, {}
    w_gain = grant(sp.get(winner), GK_AWARD["win"], wflag)
    l_gain = grant(sp.get(loser), GK_AWARD["lose"], lflag)
    w_pid, l_pid = sp.get(winner), sp.get(loser)
    if w_pid:
        st_inc(pass_record(data, w_pid), "gk_w")
    if l_pid:
        st_inc(pass_record(data, l_pid), "gk_l")
    add_report(data, report, w_pid)
    for pid2 in (sp.get("black"), sp.get("white")):
        if pid2:
            check_ach(data, pid2, pass_record(data, pid2))
    # I-29 数据验收口径：extra 带胜方颜色 + 本局是否换边，上线后按 plays.db 分段算黑方胜率
    extra = {"winner": winner, "swap": bool(room.get("swapped"))}
    log_play("gomoku", w_pid, pass_display(data, w_pid), "win", GK_AWARD["win"], extra)
    log_play("gomoku", l_pid, pass_display(data, l_pid), "lose", GK_AWARD["lose"], extra)
    return w_gain, l_gain, {winner: bool(wflag.get("hardship")),
                            loser: bool(lflag.get("hardship"))}


def gomoku_move(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    code = str(payload.get("room", ""))
    token = str(payload.get("token", ""))
    r, c = payload.get("r"), payload.get("c")
    if (not isinstance(r, int) or isinstance(r, bool)
            or not isinstance(c, int) or isinstance(c, bool)
            or not (0 <= r < GOMOKU_N and 0 <= c < GOMOKU_N)):
        h._json({"error": "这一手不在这张棋盘上"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_gomoku_room(data, code)
        if room is None:
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        if token == room["black"]:
            color = "black"
        elif token == room["white"]:
            color = "white"
        else:
            h._json({"error": "这个房间没有你的座位，看着就好"}, 403)
            return
        if room["status"] == "waiting":
            h._json({"error": "对手还没进来，稍等"}, 400)
            return
        if room["status"] == "over":
            h._json({"error": "这局已经结束了"}, 400)
            return
        if room["turn"] != color:
            h._json({"error": "还没轮到你"}, 400)
            return
        if room["board"][r][c] != 0:
            h._json({"error": "这个位置已经有子了"}, 400)
            return
        room["board"][r][c] = 1 if color == "black" else 2
        room["last"] = [r, c]
        room["moves"] += 1
        line = win_line(room["board"], r, c)
        gain = 0
        hard = False
        if line:
            room["status"] = "over"
            room["winner"] = color
            room["winline"] = line
        elif room["moves"] >= GOMOKU_N * GOMOKU_N:
            room["status"] = "over"
            room["winner"] = None
        else:
            room["turn"] = "white" if color == "black" else "black"
            # I-29 pie rule：黑方第 1 手落地后给白方开换边窗；白方直接落第 2 手 = 默示不换
            if room["moves"] == 1 and color == "black":
                room["swapOffer"] = True
            elif color == "white" and room.get("swapOffer"):
                room["swapOffer"] = False
        if room["status"] == "over":
            # rated win/loss/draw, first GK_DAILY games per pass per day
            sp = room.setdefault("seatPass", {})
            other = "white" if color == "black" else "black"
            hard = False

            if line:
                gain, _lgain, hards = _settle_rated(
                    data, room, color,
                    "{} 五子棋战胜了 {}".format(
                        pass_display(data, sp.get(color)),
                        pass_display(data, sp.get(other))))
                hard = hards.get(color, False)
            else:
                # 平局：双方同档安慰分 + gk_d（胜负结算走 _settle_rated，这里保持原样内联）
                f = {}
                gain = grant_daily(data, sp.get(color), "gk", GK_DAILY, GK_AWARD["draw"], out=f)
                grant_daily(data, sp.get(other), "gk", GK_DAILY, GK_AWARD["draw"])
                hard = bool(f.get("hardship"))
                w_pid, l_pid = sp.get(color), sp.get(other)
                for pid2 in (w_pid, l_pid):
                    if pid2:
                        st_inc(pass_record(data, pid2), "gk_d")
                extra = {"winner": None, "swap": bool(room.get("swapped"))}
                log_play("gomoku", w_pid, pass_display(data, w_pid), "draw", GK_AWARD["draw"], extra)
                log_play("gomoku", l_pid, pass_display(data, l_pid), "draw", GK_AWARD["draw"], extra)
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": room_view(room, code, token, data=data), "ptsGain": gain,
                 "hardship": hard})
    return


def gomoku_rematch(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    code = str(payload.get("room", ""))
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_gomoku_room(data, code)
        if room is None:
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        if token not in (room["black"], room["white"]):
            h._json({"error": "观战的话，看就好了"}, 403)
            return
        if room["status"] != "over":
            h._json({"error": "这局还没结束，下着呢"}, 400)
            return
        # swap seats so the loser gets black next game
        if room["white"]:
            room["black"], room["white"] = room["white"], room["black"]
            room["blackName"], room["whiteName"] = room["whiteName"], room["blackName"]
            sp = room.get("seatPass")
            if isinstance(sp, dict):
                sp["black"], sp["white"] = sp.get("white"), sp.get("black")
        room["board"] = [[0] * GOMOKU_N for _ in range(GOMOKU_N)]
        room["turn"] = "black"
        room["last"] = None
        room["winner"] = None
        room["winline"] = None
        room["moves"] = 0
        room["swapOffer"] = False   # I-29：换边窗/换边记录不跨局
        room["swapped"] = False
        room["status"] = "playing" if room["white"] else "waiting"
        room["activity"] = time.time()
        save_state(data)
        color = "black" if token == room["black"] else "white"
        h._json({"state": room_view(room, code, token, data=data), "color": color})
    return


def gomoku_swap(h, payload):
    """I-29 一手交换（pie rule，2026-11-06 拍板方案 b）：黑下第 1 手后，白方选择
    「吃掉这手改执黑」（act=swap）或「继续执白」（act=keep）。换边 = 座位/名字/seatPass
    整体对调、棋盘不动——那颗黑子随座位归新黑方（原白方），轮到新黑方下第 2 手。
    白方直接落子也等于默示不换（gomoku_move 顺带关窗）；不设专用超时——本游戏
    本来就没有回合时钟，白方离场走既有接管线，窗口跟着座位给下一位白方。"""
    code = str(payload.get("room", ""))
    token = str(payload.get("token", ""))
    act = str(payload.get("act", "swap")).strip().lower()
    if act not in ("swap", "keep"):
        act = "swap"
    with LOCK:
        data = load_state()
        room = live_gomoku_room(data, code)
        if room is None:
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        if token != room["white"]:
            if room.get("swapped") and token in (room["black"], room["white"]):
                h._json({"error": "这局的换边已经处理过了"}, 400)
            else:
                h._json({"error": "换边权在白方手上，看着就好"}, 403)
            return
        if room["status"] != "playing":
            h._json({"error": "这局不在进行中"}, 400)
            return
        if not room.get("swapOffer"):
            h._json({"error": "现在没有换边窗口（黑方第 1 手后才有）"}, 400)
            return
        room["swapOffer"] = False
        if act == "swap":
            room["black"], room["white"] = room["white"], room["black"]
            room["blackName"], room["whiteName"] = room["whiteName"], room["blackName"]
            sp = room.setdefault("seatPass", {})
            sp["black"], sp["white"] = sp.get("white"), sp.get("black")
            room["swapped"] = True
            room["turn"] = "black"   # 新黑方（原白方）接着下第 2 手
        room["activity"] = time.time()
        save_state(data)
        color = "black" if token == room["black"] else "white"
        h._json({"room": code, "token": token, "color": color,
                    "state": room_view(room, code, token, data=data)})
    return


def gomoku_resign(h, payload):
    """I-31④ 投降：立即判负，走与五连终局同一套 rated 结算（己方 gk_l+安慰分、
    对手 gk_w+胜分、段位、战报「XX 投降认负」）。与 leave（让座位）严格区分；
    对面不在场时拒绝——那种局面走接管/超时线，投降没有对手收分就成刷分口。
    防连点靠幂等：第二发进来 status 已是 over，400 挡住。"""
    code = str(payload.get("room", ""))
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_gomoku_room(data, code)
        if room is None:
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        if token == room["black"]:
            color, other = "black", "white"
        elif token == room["white"]:
            color, other = "white", "black"
        else:
            h._json({"error": "这个房间没有你的座位，看着就好"}, 403)
            return
        if room["status"] == "waiting":
            h._json({"error": "对手还没进来，退出房间就行，不用投降"}, 400)
            return
        if room["status"] == "over":
            h._json({"error": "这局已经结束了"}, 400)
            return
        # 对手在场才允许投降：左跑旗标、或心跳距今超过 TAKEOVER_STALE 都算不在。
        # 按「对手当前座位的 token」查心跳，不按颜色槽：换边/再来一局后黑↔白会改主人，
        # 颜色槽里躺的是投降者自己换边前的心跳，必然把离线对手判成在场（批 2 P2 刷分口）。
        # token 跟着人走，所以这里不需要在 swap/rematch 里再做一次心跳搬迁。
        pres = PRESENCE.setdefault(code, {})
        now = time.time()
        opp_tok = room.get(other)
        opp_seen = (pres.get("tk") or {}).get(opp_tok)
        opp_left = (pres.get("leftT") or {}).get(opp_tok)
        if opp_left or opp_seen is None or now - opp_seen >= TAKEOVER_STALE:
            h._json({"error": "对面已经不在了，不用投降——退出房间就行"}, 400)
            return
        room["status"] = "over"
        room["winner"] = other
        room["winline"] = None
        room["swapOffer"] = False
        sp = room.setdefault("seatPass", {})
        _w_gain, gain, hards = _settle_rated(
            data, room, other,
            "{} 投降认负，{} 五子棋获胜".format(
                pass_display(data, sp.get(color)),
                pass_display(data, sp.get(other))))
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": room_view(room, code, token, data=data), "ptsGain": gain,
                 "hardship": hards.get(color, False)})
    return


def gomoku_leave(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    # active (exit button) yields the seat at once; passive (pagehide
    # beacon) only stamps the heartbeat, so seat_takeable keeps the seat
    # for TAKEOVER_STALE. the stamp is persisted via activity so a restart
    # cannot hand the seat over before the grace has run
    code = str(payload.get("room", ""))
    token = str(payload.get("token", ""))
    mode = str(payload.get("mode", "active")).strip().lower()
    if mode not in ("active", "passive"):
        mode = "active"
    with LOCK:
        data = load_state()
        room = live_gomoku_room(data, code)
        if room is not None:
            now = time.time()
            pres = PRESENCE.setdefault(code, {})
            if token == room["black"]:
                color = "black"
            elif token == room["white"]:
                color = "white"
            else:
                color = None
            # 离场旗标/被动心跳都记在 token 上；颜色槽由 room_view 派生，
            # 换边后不会把 A 的离场状态错算到 B 头上
            if color and mode == "active":
                pres.setdefault("leftT", {})[token] = now
            elif color:
                pres.setdefault("tk", {})[token] = now
                room["activity"] = now
                save_state(data)
    h._json({"ok": True})
    return


def gomoku_chat(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    # banter channel for players and spectators alike; name stamped server-side,
    # stickers only from the sender's own collection
    code = str(payload.get("room", ""))
    token = str(payload.get("token", ""))
    text = str(payload.get("text", "")).strip()[:CHAT_MAXLEN]
    sticker = str(payload.get("sticker", "")).strip()
    if not text and not sticker:
        h._json({"error": "说点啥吧"}, 400)
        return
    if sticker and sticker not in STICKER_IDS:
        h._json({"error": "没这张图"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_gomoku_room(data, code)
        if room is None:
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        pres = PRESENCE.setdefault(code, {})
        specs = pres.setdefault("specs", {})
        now = time.time()
        pid = None
        if token == room["black"]:
            name, seat_key, spec_tok = room["blackName"], token, None
            pid = (room.get("seatPass") or {}).get("black")
        elif token == room["white"]:
            name, seat_key, spec_tok = room["whiteName"], token, None
            pid = (room.get("seatPass") or {}).get("white")
        elif token in specs:
            name, seat_key, spec_tok = specs[token]["name"], None, token
            pid = specs[token].get("pass")
        else:
            h._json({"error": "先进房再说话"}, 403)
            return
        if sticker:
            rec = data.get("passes", {}).get(pid) if pid else None
            if not rec or sticker not in rec.get("owned", []):
                h._json({"error": "这张图不在你的图鉴里，先去抽一张"}, 403)
                return
        if seat_key:
            # 冷却也按 token 记：换边后颜色槽会改名，按 chatB/chatW 存会串人
            chatT = pres.setdefault("chatT", {})
            if now - chatT.get(seat_key, 0) < CHAT_COOLDOWN:
                h._json({"error": "弹幕发太快了，缓缓"}, 429)
                return
            chatT[seat_key] = now
        else:
            if now - specs[spec_tok].get("chatAt", 0) < CHAT_COOLDOWN:
                h._json({"error": "弹幕发太快了，缓缓"}, 429)
                return
            specs[spec_tok]["chatAt"] = now
            specs[spec_tok]["seen"] = now
        chat = pres.setdefault("chat", [])
        msg = {"n": name, "t": text}
        if sticker:
            msg["st"] = sticker
        chat.append(msg)
        del chat[:-CHAT_MAX]
        h._json({"ok": True, "chat": chat})
    return


def gomoku_takeover(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    # a spectator claims a runaway/stepped-down seat; the board stays as-is
    code = str(payload.get("room", ""))
    token = str(payload.get("token", ""))
    want = str(payload.get("seat", ""))
    with LOCK:
        data = load_state()
        room = live_gomoku_room(data, code)
        if room is None:
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        pres = PRESENCE.setdefault(code, {})
        specs = pres.setdefault("specs", {})
        if token not in specs:
            h._json({"error": "先以观战进房，才能接盘"}, 403)
            return
        # I-37：同一通行证不能坐两头——想接的位是对家（自己的 pass 在对面）就拒绝；
        # 接的就是自己走掉的旧座则放行（等同认领归还）
        _other = "white" if want == "black" else "black"
        _my_pid = specs.get(token, {}).get("pass")
        if _my_pid and _my_pid == (room.get("seatPass") or {}).get(_other):
            h._json({"error": "这个房里你已经坐在对家了"}, 400)
            return
        now = time.time()
        options = [c for c in ("black", "white") if seat_takeable(room, pres, c, now)]
        if want in options:
            seat = want
        elif len(options) == 1:
            seat = options[0]
        else:
            h._json({"error": "现在没有能接的座位"}, 400)
            return
        spec = specs.pop(token)
        old = room["black"] if seat == "black" else room["white"]
        old_name = room["blackName"] if seat == "black" else room["whiteName"]
        old_pass = (room.get("seatPass") or {}).get(seat)
        # the displaced player keeps a spectator tag: watch, banter, re-take
        # (pass rides along so a re-take re-binds points to the right person)
        if old and old != token:
            specs[old] = {"name": old_name or spec["name"], "seen": now, "pass": old_pass}
        if seat == "black":
            room["black"], room["blackName"] = token, spec["name"]
        else:
            room["white"], room["whiteName"] = token, spec["name"]
        room.setdefault("seatPass", {})[seat] = spec.get("pass")
        pres.setdefault("tk", {})[token] = now
        pres.setdefault("leftT", {})[token] = 0
        if room["status"] != "over":
            room["status"] = "playing" if (room["black"] and room["white"]) else "waiting"
        room["activity"] = time.time()
        save_state(data)
        color = "black" if token == room["black"] else "white"
        h._json({"state": room_view(room, code, token, data=data), "color": color, "token": token})
    return


def gomoku_stepdown(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    # give up the seat, keep watching; board stays for whoever takes over
    code = str(payload.get("room", ""))
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_gomoku_room(data, code)
        if room is None:
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        pres = PRESENCE.setdefault(code, {})
        specs = pres.setdefault("specs", {})
        if token == room["black"]:
            seat, name = "black", room["blackName"]
        elif token == room["white"]:
            seat, name = "white", room["whiteName"]
        else:
            h._json({"error": "你本来就没在座位上"}, 400)
            return
        # pass rides along: a later takeover of any seat must rebind seatPass
        specs[token] = {"name": name, "seen": time.time(),
                        "pass": (room.get("seatPass") or {}).get(seat)}
        if seat == "black":
            room["black"], room["blackName"] = None, ""
            room.setdefault("seatPass", {})["black"] = None
        else:
            room["white"], room["whiteName"] = None, ""
            room.setdefault("seatPass", {})["white"] = None
        if room["status"] != "over":
            room["status"] = "waiting"
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": room_view(room, code, token, data=data)})
    return


def gomoku_state(h):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    qs = parse_qs(urlparse(h.path).query)
    code = qs.get("room", [""])[0]
    token = qs.get("token", [""])[0]
    with LOCK:
        data = load_state()
        room = live_gomoku_room(data, code)
        if room is None:
            PRESENCE.pop(code, None)
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        h._json({"state": room_view(room, code, token, data=data)})
    return


_routes = {"create": gomoku_create, "join": gomoku_join, "move": gomoku_move, "swap": gomoku_swap,
           "resign": gomoku_resign, "rematch": gomoku_rematch, "leave": gomoku_leave, "chat": gomoku_chat,
           "takeover": gomoku_takeover, "stepdown": gomoku_stepdown}


# ---------- 段位（I-04 批次 C 自 gq/points.py 随游戏迁入） ----------
GK_TIERS = ((30, "老登棋圣"), (15, "棋魂附体"), (8, "棋盘钉子户"), (3, "小区棋王"), (0, "刚学落子"))

def gomoku_tier(wins):
    for th, name in GK_TIERS:
        if wins >= th:
            return name
    return GK_TIERS[-1][1]

register("gomoku", tier_fn=gomoku_tier, routes=_routes, state_fn=gomoku_state, room_game=False,
         playing_ttl=GOMOKU_TTL)
# playing_ttl：大厅 /api/rooms 每 10 秒的 clean_game_rooms 走 shared_ttl，默认
# SHARED_PLAYING_TTL=300s 会把「双方都切后台 5 分钟」的进行中棋局连盘销毁——
# 与本游戏自己的 3 小时设计（gomoku.py GOMOKU_TTL，注释明说 turn-based, worth
# resuming）直接冲突。声明后 shared_ttl 对 gomoku 返回 10800，房间归自己的 TTL 管。
