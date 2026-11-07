# -*- coding: utf-8 -*-
"""gq.games.draw -- 你画我猜（多人，服务端权威；2026-11-05 晚从 app.py 模块化 + 改规则）

本轮规则（用户拍板）：
  1. 画师开局选词：词库随机 3 选 1，或自己输入（≤16 字）；60 秒不选自动随机。
  2. 一个人猜对后本轮继续，直到 90 秒到或所有未离开的猜的人都猜对。
  3. 猜对的答案在房内 feed 里隐藏（只显示「猜对了」），不剧透给没猜出来的人。
  4. 首个猜对的人分最多：局内积分 8/6/4/4…（名次递减），画师每被猜对一人 +2；
     抽卡积分：首猜 +8、后续猜对 +4，画师首个猜对 +6（每日 dw 15 次上限不变）。
雷区提示：feed 是全房共享的，猜对的词绝不能进 feed；错误答案照常广播。
"""
import random
import time

from gq.games import PRESENCE, beat, find_player, is_gone, prune_members
from gq.playlog import log_play
from gq.points import avatar_of, nameplate_of, add_report, check_ach, grant_daily, pass_record, st_inc
from gq.store import load_words

DRAW_ROUND_SECS = 90
DRAW_PICK_SECS = 60
DRAW_REVEAL_SECS = 8      # 揭底停留：看完词就自动轮到下一位，不用干等房主点按钮
HIT_SCORES = (8, 6, 4)     # 局内积分：第 1/2/3 个猜对，之后都 +2


def hit_score(n):
    return HIT_SCORES[n - 1] if n <= len(HIT_SCORES) else 2


def draw_setup_game(room):
    """开局定总轮数 = 开局时在场人数（每人画一轮）。中途进来的人只能猜。"""
    room["totalRounds"] = max(1, len([p for p in room["players"] if not p.get("left")]))
    room["reactions"] = {}   # 作品反应按轮次存（拍板口：跟作品存档同生命周期），开局清空


def draw_players(room):
    return room["players"]


def draw_next_painter(room):
    # rotate past players who left; everyone gone -> None
    players = room["players"]
    n = len(players)
    for step in range(1, n + 1):
        idx = (room["painterIdx"] + step) % n
        if not players[idx].get("left"):
            return idx
    return None


def draw_candidates(k=3):
    words = [w.strip() for w in load_words("draw") if isinstance(w, str) and w.strip()]
    if not words:
        return []
    return random.sample(words, min(k, len(words)))


def draw_start_round(room, word):
    """选词完成 → 进入作画阶段。"""
    room["phase"] = "draw"
    room["word"] = word
    room["strokes"] = []
    room["clearSeq"] = room.get("clearSeq", 0) + 1
    room["roundEndsAt"] = time.time() + DRAW_ROUND_SECS
    room["feed"] = []
    room["hits"] = []
    room["correctToken"] = None
    room["correctName"] = None
    room["_gains"] = {}
    painter = room["players"][room["painterIdx"] % len(room["players"])]
    room["log"] = ["第 {} 轮：{} 来画（{} 秒）".format(room["round"], painter["name"], DRAW_ROUND_SECS)]


def draw_begin_picking(room):
    """上一轮结束 → 新画师选词阶段。"""
    room["phase"] = "picking"
    room["word"] = None
    room["roundEndsAt"] = None
    room["candidates"] = draw_candidates()
    room["pickingEndsAt"] = time.time() + DRAW_PICK_SECS
    room["strokes"] = []
    room["clearSeq"] = room.get("clearSeq", 0) + 1
    room["feed"] = []
    room["hits"] = []
    room["correctToken"] = None
    room["correctName"] = None
    room["_gains"] = {}
    painter = room["players"][room["painterIdx"] % len(room["players"])]
    room["log"] = ["第 {} 轮：{} 选词中".format(room["round"], painter["name"])]


def draw_pick_word(room, word):
    """画师定词：候选之一，或自定义（≤16 字）。返回错误文案或 None。"""
    word = str(word or "").strip()
    if not word:
        return "词不能为空"
    if word in (room.get("candidates") or []):
        draw_start_round(room, word)
        return None
    word = word[:16]
    if len(word) < 1:
        return "词不能为空"
    draw_start_round(room, word)
    return None


def draw_on_guess(room, data, me):
    """猜对：记名次、记分（局内 + 抽卡）、feed 隐藏答案。全员猜对则提前收轮。
    返回 (hit_n, iscore)。"""
    painter = room["players"][room["painterIdx"] % len(room["players"])]
    hits = room.setdefault("hits", [])
    n = len(hits) + 1
    iscore = hit_score(n)
    me["score"] = me.get("score", 0) + iscore
    painter["score"] = painter.get("score", 0) + 2
    if n == 1:
        room["correctToken"] = me["token"]
        room["correctName"] = me["name"]
    gains = room.setdefault("_gains", {})
    g1 = grant_daily(data, me.get("pass"), "dw", 45, 8 if n == 1 else 4)  # 次数墙 15×3，曲线批
    if g1 and me.get("token"):
        gains[me["token"]] = gains.get(me["token"], 0) + g1
    if n == 1:
        g2 = grant_daily(data, painter.get("pass"), "dw", 45, 6)
        if g2 and painter.get("token"):
            gains[painter["token"]] = gains.get(painter["token"], 0) + g2
        add_report(data, "{} 猜中了 {} 的画（词：{}）".format(
            me["name"], painter["name"], room.get("word")), me.get("pass"))
    if me.get("pass"):
        st_inc(pass_record(data, me["pass"]), "dw_g")
    if painter.get("pass"):
        st_inc(pass_record(data, painter["pass"]), "dw_p")
    for p in (me, painter):
        if p.get("pass"):
            check_ach(data, p["pass"], pass_record(data, p["pass"]))
            log_play("draw", p["pass"], p["name"], "hit", iscore if p is me else 2)
    hits.append({"token": me["token"], "name": me["name"], "n": n})
    room.setdefault("feed", []).append(
        {"n": me["name"], "t": "猜对了！第 {} 个，局内 +{}".format(n, iscore), "ok": True})
    del room["feed"][:-40]
    # 所有还在场的猜的人都猜对了 → 提前收轮
    active = [p for p in room["players"] if not p.get("left") and p["token"] != painter["token"]]
    if len(hits) >= len(active):
        draw_end_round(room, data)
    return n, iscore


def draw_end_round(room, data):
    """收轮进 reveal：分已在每次猜对时结过，这里只收尾。"""
    painter = room["players"][room["painterIdx"] % len(room["players"])]
    room["phase"] = "reveal"
    room["revealWord"] = room.get("word")
    room["revealEndsAt"] = time.time() + DRAW_REVEAL_SECS
    hits = room.get("hits", [])
    if hits:
        names = "、".join(h["name"] for h in hits)
        room["log"].append("本轮 {} 人猜对（{}），词是「{}」".format(
            len(hits), names, room.get("word")))
    else:
        room["_gains"] = {}  # 没人猜中：清掉上一轮的入账，别让 view 读到旧账
        room["log"].append("时间到，没人猜出来。词是「{}」".format(room.get("word")))


def draw_finish(room, data):
    """总轮数打满（或人都走光）：出排名、上战报、记游玩日志。"""
    room["phase"] = "over"
    room["revealEndsAt"] = None
    standings = sorted(room["players"], key=lambda p: -p.get("score", 0))
    room["standings"] = [{"name": p["name"], "score": p.get("score", 0)} for p in standings]
    if standings and standings[0].get("score", 0) > 0:
        add_report(data, "{} 拿下你画我猜（{} 分）".format(
            standings[0]["name"], standings[0]["score"]), standings[0].get("pass"))
        room["log"].append("对局结束！{} 第一（{} 分）".format(standings[0]["name"], standings[0]["score"]))
    else:
        room["log"].append("对局结束，全员白板。")
    for p in room["players"]:
        if p.get("pass"):
            log_play("draw", p["pass"], p["name"], "finish", p.get("score", 0))


def draw_advance(room, data):
    """reveal 之后的推进：打满总轮数（或人走光）就收官，否则轮到下一位画师。
    返回是否有变更（调用方决定是否 save）。"""
    if room["phase"] != "reveal":
        return False
    if room.get("totalRounds") and room["round"] >= room["totalRounds"]:
        draw_finish(room, data)
        return True
    idx = draw_next_painter(room)
    if idx is None:
        draw_finish(room, data)
        return True
    room["round"] += 1
    room["painterIdx"] = idx
    draw_begin_picking(room)
    return True


def draw_tick(room, data, now):
    """state 轮询的惰性推进：选词超时自动定词、作画超时/画师走光自动收轮、
    揭底停留够 8 秒自动轮转。返回是否有变更（调用方决定是否 save）。"""
    if room["status"] != "playing" or not room["players"]:
        return False
    painter = room["players"][room["painterIdx"] % len(room["players"])]
    if room["phase"] == "picking":
        if (is_gone(painter, now) or heartbeat_stale(room, room["code"], painter["token"], now)
                or now > room.get("pickingEndsAt", 0)):
            word = (room.get("candidates") or [None])[0]
            if not word:
                cands = draw_candidates()
                word = cands[0] if cands else "词库空了"
            draw_start_round(room, word)
            return True
        return False
    if room["phase"] == "draw":
        # A-02:画师手机断网/杀后台不会置 left,原来全员干等满 90 秒;
        # 心跳(state 轮询)超 20s 没动就收轮
        if (is_gone(painter, now) or heartbeat_stale(room, room["code"], painter["token"], now)
                or now > room["roundEndsAt"]):
            draw_end_round(room, data)
            return True
    if room["phase"] == "reveal":
        if now > room.get("revealEndsAt", 0):
            return draw_advance(room, data)
        # 兜底二：点齐后有人离场使 need 降到已满足——轮询惰性补推进
        if _react_quorum(room, (room.get("reactions") or {}).get(str(room.get("round"))) or {}):
            return draw_advance(room, data)
        return False
    return False


def _react_quorum(room, cur):
    """反应点齐判定：所有未离开玩家（含画师）都表过态——与「全员猜对提前收轮」同口径。"""
    alive = [p for p in room["players"] if not p.get("left")]
    return bool(alive) and all(p["token"] in cur for p in alive)


def draw_react(h, payload):
    """作品反应（2026-11-07 拍板，I-25b 的落地方案）：reveal 窗口内对画师作品点赞/点踩。
    四口拍定：聚合计数（不公开谁点了什么，敢踩不伤人）/ 不折算积分（纯表达，不新开铸分口）/
    点齐口径 = 所有未离开玩家 / 反应跟作品存档同生命周期（按轮次存、随房间态落盘，
    以后作品墙/纪念册可显示「N 赞 N 踩」）。点齐 → 立即 draw_advance；
    8 秒自动轮转保留为兜底（挂机的人卡不住场）。再点同票 = 取消，点另一票 = 改票。"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    vote = payload.get("vote")
    if vote not in (1, -1):
        h._json({"error": "反应只有赞（1）和踩（-1）"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "draw", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        if room["phase"] != "reveal":
            h._json({"error": "反应只在揭晓那几秒有"}, 400)
            return
        cur = room.setdefault("reactions", {}).setdefault(str(room["round"]), {})
        if cur.get(token) == vote:
            del cur[token]          # 再点同票 = 取消
        else:
            cur[token] = vote       # 首点 / 换票
        advanced = _react_quorum(room, cur) and draw_advance(room, data)
        if advanced:
            room["activity"] = time.time()
        save_state(data)
        h._json({"state": draw_view(room, code, token, 0, data=data), "advanced": advanced})
    return


def _react_view(r, token):
    """reveal 窗口的反应聚合计数（拍板：不公开谁点了什么，只给总数 + 自己的票）。"""
    if r["phase"] != "reveal":
        return None
    cur = (r.get("reactions") or {}).get(str(r.get("round"))) or {}
    up = sum(1 for v in cur.values() if v == 1)
    alive = [p for p in r["players"] if not p.get("left")]
    return {"up": up, "down": len(cur) - up, "mine": cur.get(token, 0),
            "have": len(cur), "need": len(alive)}


def draw_view(r, code, token, since, data=None):
    """房间视图：thinking of it as "render what this token may see".
    strokes 增量、feed、选词候选（只给画师）、命中数。"""
    pres = PRESENCE.setdefault(code, {})
    if token:
        beat(pres, code, token)
    prune_members(pres)
    members = pres.get("members", {})
    me = find_player(r, token) if token else None
    pi = r["painterIdx"] % len(r["players"]) if r["players"] else None
    is_painter = bool(me and pi is not None and r["players"][pi]["token"] == token)
    over_round = r["phase"] == "reveal"
    strokes = r.get("strokes", [])
    hits = r.get("hits", [])
    st = {"code": r["code"], "status": r["status"], "phase": r["phase"], "round": r["round"],
          "host": token == r["host"],
          "totalRounds": r.get("totalRounds"),
          "players": [{"name": p["name"], "av": avatar_of(data, p.get("pass")), "pid": p.get("pass") or None,
                       "np": nameplate_of(data, p.get("pass")), "here": p["token"] in members,
                       "left": bool(p.get("left")), "score": p.get("score", 0)} for p in r["players"]],
          "painterName": r["players"][pi]["name"] if pi is not None else "",
          "roundEndsAt": int(r["roundEndsAt"] * 1000) if r.get("roundEndsAt") and r["phase"] == "draw" else None,
          "pickingEndsAt": int(r["pickingEndsAt"] * 1000) if r.get("pickingEndsAt") and r["phase"] == "picking" else None,
          "revealEndsAt": int(r["revealEndsAt"] * 1000) if r.get("revealEndsAt") and r["phase"] == "reveal" else None,
          "serverNow": int(time.time() * 1000),
          "feed": r.get("feed", [])[-30:],
          "log": r["log"][-6:],
          "word": r.get("word") if (is_painter or over_round or r["status"] != "playing") else None,
          "correctName": r.get("correctName"),
          "hitCount": len(hits),
          "wordLen": (len(r.get("word") or "") if r["phase"] == "draw" else None),
          "react": _react_view(r, token),
          "art": (r.get("art") or {}).get(str(r["round"])) if (r["phase"] == "reveal" or r["status"] != "playing") else None,
          "strokes": strokes[since:] if since <= len(strokes) else [],
          "strokesLen": len(strokes),
          "clearSeq": r.get("clearSeq", 0)}
    if is_painter and r["phase"] == "picking":
        st["candidates"] = r.get("candidates") or []
    if r["phase"] == "over":
        st["standings"] = r.get("standings") or []
    if me:
        st["you"] = {"name": me["name"], "isPainter": is_painter,
                     "done": any(h["token"] == token for h in hits)}
    if over_round:
        st["myGain"] = (r.get("_gains") or {}).get(token, 0)
    return st


# ---------- 路由（I-04 批次 B 自 app.py 原样迁入） ----------
import uuid
from gq.auth import pass_id
from gq.registry import register
from gq.rooms import MAX_NAME, alloc_code, clean_game_rooms, game_rooms, heartbeat_stale, live_shared_room, resume_player, settle_shared_room
from gq.store import LOCK, load_state, save_state
from urllib.parse import parse_qs, urlparse

def draw_create(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    name = str(payload.get("name", "")).strip()[:MAX_NAME]
    if not name:
        h._json({"error": "先起个名字"}, 400)
        return
    with LOCK:
        data = load_state()
        rooms = game_rooms(data, "draw")
        clean_game_rooms(rooms, "draw")
        code = alloc_code(data)
        if not code:
            h._json({"error": "房间号抽不出来了，再试一次"}, 400)
            return
        token = uuid.uuid4().hex
        pid0 = pass_id(payload)
        if pid0:
            pass_record(data, pid0)["name"] = name
        rooms[code] = {"code": code, "created": time.time(), "activity": time.time(),
                       "host": token, "round": 0, "status": "lobby", "phase": None,
                       "painterIdx": 0, "word": None, "strokes": [], "clearSeq": 0,
                       "roundEndsAt": None, "feed": [], "log": [],
                       "correctToken": None, "correctName": None,
                       "players": [{"token": token, "name": name, "pass": pass_id(payload), "score": 0}]}
        save_state(data)
    h._json({"room": code, "token": token, "state": draw_view(rooms[code], code, token, 0, data=data)})
    return


def draw_join(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    name = str(payload.get("name", "")).strip()[:MAX_NAME]
    code = str(payload.get("room", "")).strip()
    tok = str(payload.get("token", ""))
    if not name:
        h._json({"error": "先起个名字"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "draw", code)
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
                h._json({"room": code, "token": tok, "state": draw_view(room, code, tok, 0, data=data)})
                return
            if room["status"] == "lobby":
                room["players"] = [p for p in room["players"] if p is not me]
                save_state(data)
            else:
                # L-01：对局中凭旧 token 回来 = force 接管原座（清 left，同 I-07 牌桌语义）
                # ——之前被丢成无 token 观战，且原座留在 players 里成幽灵
                resume_player(me, room, now, force=True)
                room["activity"] = now
                save_state(data)
                h._json({"room": code, "token": tok, "state": draw_view(room, code, tok, 0, data=data)})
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
                            "state": draw_view(room, code, _same["token"], 0, data=data)})
                return
        if room["status"] != "lobby" or len(room["players"]) >= 8:
            if len(room["players"]) < 8:
                # L-01：对局中进房也发 token 入座（队尾追加，painterIdx 绝对索引取模，
                # 不打乱当前轮；新座位从下一轮起参与轮转）——之前纯观战无 token，
                # 半路进房的人永远上不了桌
                token = uuid.uuid4().hex
                pid0 = pass_id(payload)
                if pid0:
                    pass_record(data, pid0)["name"] = name
                room["players"].append({"token": token, "name": name, "pass": pid0, "score": 0})
                room["activity"] = time.time()
                save_state(data)
                h._json({"room": code, "token": token, "state": draw_view(room, code, token, 0, data=data)})
                return
            h._json({"spectator": True, "room": code, "state": draw_view(room, code, None, 0, data=data)})
            return
        token = uuid.uuid4().hex
        pid0 = pass_id(payload)
        if pid0:
            pass_record(data, pid0)["name"] = name
        room["players"].append({"token": token, "name": name, "pass": pid0, "score": 0})
        room["activity"] = time.time()
        save_state(data)
        h._json({"room": code, "token": token, "state": draw_view(room, code, token, 0, data=data)})
    return


def draw_word(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    # 画师定词：词库三选一，或自定义 ≤16 字
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "draw", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        painter = room["players"][room["painterIdx"] % len(room["players"])] if room["players"] else None
        if room["status"] != "playing" or room["phase"] != "picking" or not painter or painter["token"] != token:
            h._json({"error": "现在不是你选词"}, 403)
            return
        err = draw_pick_word(room, payload.get("word"))
        if err:
            h._json({"error": err}, 400)
            return
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": draw_view(room, code, token, 0, data=data)})
    return


def draw_stroke(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "draw", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        painter = room["players"][room["painterIdx"] % len(room["players"])] if room["players"] else None
        if room["status"] != "playing" or room["phase"] != "draw" or not painter or painter["token"] != token:
            h._json({"error": "现在不是你画"}, 403)
            return
        kind = str(payload.get("kind", "add"))
        if kind == "undo":
            if room["strokes"]:
                room["strokes"].pop()
        elif kind == "clear":
            room["strokes"] = []
            room["clearSeq"] += 1
        else:
            seq = payload.get("seq")
            points = payload.get("points")
            color = str(payload.get("c", ""))[:9]
            w = payload.get("w")
            ok = (isinstance(seq, int) and not isinstance(seq, bool)
                  and isinstance(points, list) and 1 <= len(points) <= 600
                  and all(isinstance(pt, list) and len(pt) == 2
                          and isinstance(pt[0], int) and isinstance(pt[1], int)
                          and 0 <= pt[0] <= 2000 and 0 <= pt[1] <= 2000 for pt in points)
                  and isinstance(w, int) and 1 <= w <= 24)
            if not ok:
                h._json({"error": "笔画数据不对"}, 400)
                return
            if seq == len(room["strokes"]) + 1:
                if len(room["strokes"]) >= 400:
                    h._json({"error": "画不下了，清一下再画"}, 400)
                    return
                room["strokes"].append({"seq": seq, "points": points, "c": color, "w": w})
            elif 1 <= seq <= len(room["strokes"]):
                room["strokes"][seq - 1] = {"seq": seq, "points": points, "c": color, "w": w}
        room["activity"] = time.time()
        save_state(data)
        # len is the authoritative stroke count: the client reconciles its
        # seq counter against it, so undo/tap/reorder can never desync it
        h._json({"ok": True, "len": len(room["strokes"])})
    return


def draw_guess(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "draw", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        painter = room["players"][room["painterIdx"] % len(room["players"])] if room["players"] else None
        if room["status"] != "playing" or room["phase"] != "draw":
            h._json({"error": "这一轮已经结束了"}, 400)
            return
        if painter and painter["token"] == token:
            h._json({"error": "画画的人不能猜"}, 403)
            return
        if any(h["token"] == token for h in room.get("hits", [])):
            h._json({"error": "你已经猜对了，等下一轮"}, 400)
            return
        text = str(payload.get("text", "")).strip()[:30]
        if not text:
            h._json({"error": "先写个答案"}, 400)
            return
        feed = room.setdefault("feed", [])
        if text.replace(" ", "").lower() == str(room.get("word", "")).replace(" ", "").lower():
            # 猜对：记名次分，本轮继续；答案只藏在服务端，feed 不剧透
            draw_on_guess(room, data, me)
        else:
            feed.append({"n": me["name"], "t": text})
            del feed[:-40]
        room["activity"] = time.time()
        save_state(data)
        h._json({"ok": True})
    return


def draw_state(h):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    qs = parse_qs(urlparse(h.path).query)
    code, token = qs.get("room", [""])[0], qs.get("token", [""])[0]
    try:
        since = max(0, int(qs.get("since", ["0"])[0]))
    except ValueError:
        since = 0
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "draw", code)
        if room is None:
            PRESENCE.pop(code, None)
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        me = find_player(room, token) if token else None
        now = time.time()
        settled = settle_shared_room(data, "draw", room, code, now)
        resumed = bool(me and resume_player(me, room, now))
        before = room["phase"]
        ticked = draw_tick(room, data, now)
        if room["phase"] != before or ticked or resumed or settled:
            save_state(data)
        h._json({"state": draw_view(room, code, token, since, data=data)})
    return


def draw_start_next(h, payload):
    """start/next 共用：开局/下一轮（I-04 批次 B 自 app.py 原样迁入）"""
    path = h.path.split("?")[0]
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "draw", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        if path == "/api/draw/start":
            if room["status"] != "lobby" and room.get("phase") != "over":
                h._json({"error": "对局已经开始了"}, 400)
                return
            if token != room["host"]:
                h._json({"error": "等房主开局"}, 403)
                return
            alive = [p for p in room["players"] if not p.get("left")]
            if len(alive) < 2:
                h._json({"error": "人不够，至少 2 人"}, 400)
                return
            if room.get("phase") == "over":
                for p in room["players"]:   # 再来一局：清分重开
                    p["score"] = 0
                room["standings"] = []
                room["log"] = []
            room["round"] = 0
            room["painterIdx"] = -1
            room["status"] = "playing"
            draw_setup_game(room)
        elif room["phase"] != "reveal":
            h._json({"error": "这轮还没结束"}, 400)
            return
        if room.get("totalRounds") and room["round"] >= room["totalRounds"]:
            draw_advance(room, data)        # 打满轮数 → 收官而不是再开一轮
            room["activity"] = time.time()
            save_state(data)
            h._json({"state": draw_view(room, code, token, 0, data=data)})
            return
        idx = draw_next_painter(room)
        if idx is None:
            draw_advance(room, data)
            room["activity"] = time.time()
            save_state(data)
            h._json({"state": draw_view(room, code, token, 0, data=data)})
            return
        room["round"] += 1
        room["painterIdx"] = idx
        draw_begin_picking(room)
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": draw_view(room, code, token, 0, data=data)})
    return


def draw_art(h, payload):
    """拍板口 15（2026-11-07）：作品存档——reveal 窗口内画师上传本轮 canvas
    dataURL，存进房间（最多留 5 张）。你画我猜的最大晒点就是那幅画，原来随轮清空。"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    img = str(payload.get("img", ""))
    rnd = payload.get("round")
    if not (isinstance(rnd, int) and not isinstance(rnd, bool)):
        h._json({"error": "轮数不对"}, 400)
        return
    if not img.startswith("data:image/") or len(img) > 400_000:
        h._json({"error": "图片格式不对或太大"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "draw", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在局里"}, 404)
            return
        pi = room["painterIdx"] % len(room["players"])
        if room["players"][pi]["token"] != token:
            h._json({"error": "只有画师能存作品"}, 403)
            return
        if room["phase"] != "reveal":
            h._json({"error": "只在亮词那几秒能存"}, 400)
            return
        art = room.setdefault("art", {})
        art[str(rnd)] = img
        while len(art) > 5:                       # 只留最近 5 张，state.json 不撑爆
            del art[sorted(art.keys(), key=lambda k: int(k))[0]]
        room["activity"] = time.time()
        save_state(data)
        h._json({"ok": True})
    return


_routes = {"create": draw_create, "join": draw_join, "word": draw_word, "stroke": draw_stroke, "guess": draw_guess, "start": draw_start_next, "next": draw_start_next, "art": draw_art, "react": draw_react}


# ---------- 段位（I-04 批次 C 自 gq/points.py 随游戏迁入） ----------
DRAW_TIERS = ((15, "读心大师"), (8, "眼力惊人"), (3, "有点眼力"), (1, "初窥门径"), (0, "看个热闹"))

def draw_tier(guesses):
    for th, name in DRAW_TIERS:
        if guesses >= th:
            return name
    return "看个热闹"

register("draw", tier_fn=draw_tier, routes=_routes, state_fn=draw_state, room_game=True)
