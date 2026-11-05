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
from gq.points import add_report, check_ach, grant_daily, pass_record, st_inc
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
    g1 = grant_daily(data, me.get("pass"), "dw", 15, 8 if n == 1 else 4)
    if g1 and me.get("token"):
        gains[me["token"]] = gains.get(me["token"], 0) + g1
    if n == 1:
        g2 = grant_daily(data, painter.get("pass"), "dw", 15, 6)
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
        if is_gone(painter, now) or now > room.get("pickingEndsAt", 0):
            word = (room.get("candidates") or [None])[0]
            if not word:
                cands = draw_candidates()
                word = cands[0] if cands else "词库空了"
            draw_start_round(room, word)
            return True
        return False
    if room["phase"] == "draw":
        if is_gone(painter, now) or now > room["roundEndsAt"]:
            draw_end_round(room, data)
            return True
    if room["phase"] == "reveal":
        if now > room.get("revealEndsAt", 0):
            return draw_advance(room, data)
    return False


def draw_view(r, code, token, since):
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
          "players": [{"name": p["name"], "here": p["token"] in members,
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
