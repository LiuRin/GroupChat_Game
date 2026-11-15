# -*- coding: utf-8 -*-
"""骗子酒馆：2～4 人经典扑克牌，服务端持有手牌与左轮位置"""
import random
import time

from gq.playlog import log_play
from gq.points import (add_report, avatar_of, check_ach, grant_daily, honor_of, nameplate_of,
                       pass_record, st_inc, st_max)
from gq.registry import register
from gq.rooms import (PRESENCE, beat, ensure_host, find_player, live_shared_room,
                      prune_members, shared_room_shell)
from gq.store import LOCK, load_state, save_state

PLAYER_MAX = 4
TURN_SECS = 30
REVEAL_SECS = 5
WIN_PTS = 8
DAILY_WINS = 10
RANKS = ("A", "K", "Q")


def card_rank(card):
    return RANKS[card // 6] if card < 18 else "Joker"


def liar_room(code, token, name, pid):
    return {"code": code, "created": time.time(), "activity": time.time(),
            "host": token, "status": "lobby", "phase": None,
            "players": [{"token": token, "name": name, "pass": pid, "score": 0}],
            "hands": {}, "round": 0, "tableRank": None, "turn": None,
            "turnEndsAt": None, "last": None, "reveal": None,
            "revealEndsAt": None, "winner": None, "revision": 0, "log": []}


def liar_alive(room):
    return [i for i, p in enumerate(room["players"]) if p["alive"]]


def liar_next(room, seat):
    n = len(room["players"])
    return next((seat + step) % n for step in range(1, n + 1)
                if room["players"][(seat + step) % n]["alive"]
                and room["hands"][room["players"][(seat + step) % n]["token"]])


def liar_round(room, now, first):
    deck = list(range(20))
    random.shuffle(deck)
    alive = liar_alive(room)
    room["hands"] = {p["token"]: [] for p in room["players"]}
    for j, seat in enumerate(alive):
        room["hands"][room["players"][seat]["token"]] = sorted(deck[j * 5:j * 5 + 5])
    room["round"] += 1
    room["tableRank"] = random.choice(RANKS)
    room["phase"] = "playing"
    room["last"] = None
    room["reveal"] = None
    room["revealEndsAt"] = None
    room["turn"] = first if first in alive else liar_next(room, first)
    room["turnEndsAt"] = now + TURN_SECS
    room["revision"] += 1
    room["log"].append("第 {} 轮：桌面都是 {}".format(room["round"], room["tableRank"]))
    room["log"] = room["log"][-30:]


def liar_start(room, now):
    for p in room["players"]:
        p.update(alive=True, shots=0, bullet=random.randrange(1, 7), gain=0, hardship=False)
    room["status"] = "playing"
    room["round"] = 0
    room["winner"] = None
    room["lastCaller"] = None
    room["challengeStreak"] = 0
    room["log"] = []
    liar_round(room, now, random.randrange(len(room["players"])))


def liar_must_challenge(room):
    return bool(room["last"] and sum(bool(room["hands"][room["players"][i]["token"]])
                                     for i in liar_alive(room)) == 1)


def liar_can_challenge(room, me):
    # 强制质疑态、且负担恰好落在出牌者本人头上（liar_next 自绕回他）时放行自我质疑：
    # 否则超时兜底（tick 自动质疑）永远被拒，桌子冻结到 TTL。自我质疑两种判罚结果
    # 都罚自己（honest→罚质疑者、有假→罚出牌者），能推进。turn 在别人手上时
    # 超时会正常兜底，出牌者依旧不能自我质疑（不许无意义自罚）。
    return bool(room["phase"] == "playing" and room["last"] and me
                and me["alive"]
                and (room["players"][room["last"]["seat"]] is not me
                     or (liar_must_challenge(room)
                         and room["players"][room["turn"]] is me)))


def liar_on_play(room, me, cards, now):
    if room["phase"] != "playing":
        return "现在不能出牌"
    if room["players"][room["turn"]]["token"] != me["token"]:
        return "还没轮到你"
    if liar_must_challenge(room):
        return "其他人都出完了，这一手必须质疑"
    if (not isinstance(cards, list) or not 1 <= len(cards) <= 3
            or any(type(c) is not int for c in cards) or len(set(cards)) != len(cards)):
        return "一次选 1～3 张不同的手牌"
    hand = room["hands"][me["token"]]
    if any(c not in hand for c in cards):
        return "只能出自己的手牌"
    for c in cards:
        hand.remove(c)
    room["last"] = {"seat": room["turn"], "cards": cards[:]}
    room["log"].append("{} 扣下 {} 张，声称都是 {}".format(me["name"], len(cards), room["tableRank"]))
    room["turn"] = liar_next(room, room["turn"])
    room["turnEndsAt"] = now + TURN_SECS
    room["revision"] += 1
    room["log"] = room["log"][-30:]


def liar_finish(room, data):
    for seat, p in enumerate(room["players"]):
        won = seat == room["winner"]
        flag = {}
        p["gain"] = grant_daily(data, p.get("pass"), "liar", DAILY_WINS, WIN_PTS, out=flag) if won else 0
        p["hardship"] = bool(flag.get("hardship"))
        if p.get("pass"):
            rec = pass_record(data, p["pass"])
            st_inc(rec, "liar_n")
            if won:
                st_inc(rec, "liar_w")
            check_ach(data, p["pass"], rec)
            log_play("liar", p["pass"], p["name"], "win" if won else "lose", p["gain"],
                     extra={"Rounds": room["round"], "Shots": p["shots"]})
    winner = room["players"][room["winner"]]
    add_report(data, "{} 骗子酒馆活到了最后（{} 人局 · {} 轮）".format(
        winner["name"], len(room["players"]), room["round"]), winner.get("pass"))


def liar_on_challenge(room, data, me, now):
    if room["phase"] != "playing" or room["last"] is None:
        return "还没有可以质疑的牌"
    if not liar_can_challenge(room, me):
        return "只有出牌者以外的存活玩家能质疑"
    caller = next(i for i, p in enumerate(room["players"]) if p is me)
    last = room["last"]
    honest = all(card_rank(c) in (room["tableRank"], "Joker") for c in last["cards"])
    room["challengeStreak"] = room.get("challengeStreak", 0) + 1 if room.get("lastCaller") == caller else 1
    room["lastCaller"] = caller
    if me.get("pass"):
        rec = pass_record(data, me["pass"])
        st_max(rec, "liar_challenge_streak", room["challengeStreak"])
        if not honest:
            st_inc(rec, "liar_caught")
        check_ach(data, me["pass"], rec)
    loser = caller if honest else last["seat"]
    p = room["players"][loser]
    p["shots"] += 1
    dead = p["shots"] == p["bullet"]
    p["alive"] = not dead
    if not dead and p["shots"] == 5 and p.get("pass"):
        rec = pass_record(data, p["pass"])
        st_inc(rec, "liar_survive5")
        check_ach(data, p["pass"], rec)
    room["reveal"] = {"CallerSeat": caller, "OwnerSeat": last["seat"],
                      "Cards": last["cards"][:], "Honest": honest,
                      "LoserSeat": loser, "Shot": p["shots"], "Dead": dead}
    room["log"].append("{} 质疑 {}：{}，{} 第 {} 次击发，{}".format(
        me["name"], room["players"][last["seat"]]["name"],
        "全是真牌" if honest else "抓到假牌", p["name"], p["shots"], "出局" if dead else "空膛，存活"))
    room["turnEndsAt"] = None
    room["revision"] += 1
    alive = liar_alive(room)
    if len(alive) == 1:
        room["phase"] = "over"
        room["winner"] = alive[0]
        room["revealEndsAt"] = None
        room["log"].append("{} 活到了最后".format(room["players"][alive[0]]["name"]))
        liar_finish(room, data)
    else:
        room["phase"] = "reveal"
        room["revealEndsAt"] = now + REVEAL_SECS
    room["log"] = room["log"][-30:]


def liar_tick(room, data, now):
    if room["status"] != "playing" or room["phase"] == "over":
        return False
    if room["phase"] == "reveal":
        if now < room["revealEndsAt"]:
            return False
        liar_round(room, now, room["reveal"]["LoserSeat"])
    elif now >= room["turnEndsAt"]:
        me = room["players"][room["turn"]]
        if liar_must_challenge(room):
            liar_on_challenge(room, data, me, now)
        else:
            liar_on_play(room, me, room["hands"][me["token"]][:1], now)
    else:
        return False
    room["activity"] = now
    return True


def liar_view(room, code, token, now=None, data=None):
    now = time.time() if now is None else now
    pres = PRESENCE.setdefault(code, {})
    if token and find_player(room, token):
        beat(pres, code, token)
    prune_members(pres)
    members = pres.get("members", {})
    me = find_player(room, token) if token else None
    started = room["status"] == "playing"
    players = [{"Seat": i, "Name": p["name"], "Avatar": avatar_of(data, p.get("pass")),
                "Pid": p.get("pass"), "Nameplate": nameplate_of(data, p.get("pass")),
                "Honor": honor_of(data, p.get("pass")),
                "Here": p["token"] in members, "Left": bool(p.get("left")),
                "Alive": p["alive"] if started else True,
                "Shots": p["shots"] if started else 0,
                "CardCount": len(room["hands"].get(p["token"], []))}
               for i, p in enumerate(room["players"])]
    last = room["last"]
    return {"Code": code, "Status": room["status"], "Phase": room["phase"],
            "Host": bool(token and token == room["host"]), "Round": room["round"],
            "TableRank": room["tableRank"], "Players": players, "TurnSeat": room["turn"],
            "TurnEndsAt": int(room["turnEndsAt"] * 1000) if room["turnEndsAt"] else None,
            "RevealEndsAt": int(room["revealEndsAt"] * 1000) if room["revealEndsAt"] else None,
            "Last": {"Seat": last["seat"], "Count": len(last["cards"])} if last else None,
            "Reveal": room["reveal"], "WinnerSeat": room["winner"],
            "MustChallenge": liar_must_challenge(room) if room["phase"] == "playing" else False,
            "Revision": room["revision"], "Log": room["log"][-8:], "ServerNow": int(now * 1000),
            "You": {"Seat": next(i for i, p in enumerate(room["players"]) if p is me),
                    "Hand": room["hands"].get(token, []),
                    "IsTurn": room["phase"] == "playing" and room["players"][room["turn"]] is me,
                    "CanChallenge": liar_can_challenge(room, me),
                    "Gain": me.get("gain", 0), "Hardship": bool(me.get("hardship"))}
                   if me else None}


def liar_start_route(h, payload):
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "liar", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        if room["status"] != "lobby" and room["phase"] != "over":
            h._json({"error": "对局已经开始了"}, 400)
            return
        if room["host"] != token:
            h._json({"error": "等房主开局"}, 403)
            return
        players = [p for p in room["players"] if not p.get("left")]
        if len(players) < 2:
            h._json({"error": "骗子酒馆至少要 2 个人"}, 400)
            return
        room["players"] = players
        ensure_host(room, code)
        now = time.time()
        liar_start(room, now)
        room["activity"] = now
        save_state(data)
        h._json({"state": liar_view(room, code, token, now, data=data)})


def liar_action(h, payload, challenge=False):
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "liar", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        now = time.time()
        ticked = liar_tick(room, data, now)
        if ticked:
            save_state(data)
        if type(payload.get("Revision")) is not int or payload["Revision"] != room["revision"]:
            h._json({"error": "牌桌已经更新，看看现在轮到谁", "state": liar_view(room, code, token, now, data=data)}, 400)
            return
        err = (liar_on_challenge(room, data, me, now) if challenge
               else liar_on_play(room, me, payload.get("Cards"), now))
        if err:
            h._json({"error": err}, 400)
            return
        room["activity"] = now
        save_state(data)
        h._json({"state": liar_view(room, code, token, now, data=data)})


def liar_play(h, payload):
    liar_action(h, payload)


def liar_challenge(h, payload):
    liar_action(h, payload, challenge=True)


_routes = shared_room_shell("liar", "骗子酒馆", PLAYER_MAX, liar_room, liar_start)
_routes.update(start=liar_start_route, play=liar_play, challenge=liar_challenge)
register("liar", routes=_routes, view=liar_view, tick=liar_tick,
         room_game=True, max_players=PLAYER_MAX)
