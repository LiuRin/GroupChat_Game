# -*- coding: utf-8 -*-
"""gq.games.ddz -- 斗地主（3 人，硬防伪，服务端权威；2026-11-05 牌桌批一作）

规则（用户拍板，见 docs/ROADMAP.md「牌桌批」）：
  1. 发牌 17×3 + 3 底牌；叫分 1/2/3（后叫须更高，流叫重发），地主收底牌明示。
  2. 出牌轮转：跟上家牌型或炸弹/王炸压；炸弹王炸翻倍；春天/反春再翻（只翻展示倍数）。
  3. 断线代打（无 AI 的确定性规则）：叫分超时/掉线 → 不叫；出牌超时/掉线 →
     能不出就不出（pass），轮到自由出牌时打最小单张。玩家回来即接管。
  4. 积分：grant_daily("dz", 10 局/天)——地主胜 +8、农民胜 +4、败方 0；
     倍数只进战报和局内展示，不翻站内分。

雷区提示：hands 按 token 存，**任何 view 都只带自己的手牌**；底牌只在叫分
结束后公开。cards 编码：0..51 = 13 点 × 4 花色（0=♠3 … 51=♥2），52 小王 53 大王。
"""
import random
import time

from gq.registry import register
from gq.rooms import (PRESENCE, beat, find_player, is_gone, live_shared_room,
                      prune_members, shared_room_shell, settle_bets)
from gq.playlog import log_play
from gq.points import avatar_of, nameplate_of, honor_of, add_report, check_ach, grant_daily, pass_record, st_inc
from gq.store import LOCK, load_state, save_state

DDZ_PLAYER_MAX = 3
BID_SECS = 15
TURN_SECS = 30
DDZ_BID_CAP = 10          # dz 每日限 10 局（按次）；曲线批**没**跟着 ×3——它同时是
                          # I-11 下注的流量闸，放开等于放大小号互倒分的日吞吐
LANDLORD_WIN_PTS = 8      # 地主胜站内分
FARMER_WIN_PTS = 4        # 农民胜每人站内分

RANK_NAME = ("3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "2")
TYPE_NAME = {"single": "单张", "pair": "对子", "triple": "三张", "triple1": "三带一",
             "triple2": "三带对", "straight": "顺子", "pairseq": "连对", "plane": "飞机",
             "plane1": "飞机带小翼", "plane2": "飞机带大翼", "four2": "四带二",
             "four2p": "四带两对", "bomb": "炸弹", "rocket": "王炸"}


def card_value(c):
    """牌号 → 比大小的点数（3..15，小王 16、大王 17）。

    编码是 13 点 × 4 花色：0..51，`c // 4` 就是点数下标；52/53 是两张王。
    """
    # 出牌比大小的序：3..2 是 3..15，小王 16 大王 17
    return 3 + c // 4 if c < 52 else c - 36


def card_label(c):
    """牌号 → 中文牌面（如 `3♠`、`小王`、`大王`），日志/战报用。"""
    if c == 52:
        return "小王"
    if c == 53:
        return "大王"
    return RANK_NAME[c // 4] + "♠♥♣♦"[c % 4]


def cards_label(cards):
    """一组牌 → 按点数排好的一行文本（只用于日志与结算展示）。"""
    return " ".join(card_label(c) for c in sorted(cards, key=card_value))


# ---------- 牌型判定：返回 (type, value, n) 或 None ----------
def _consecutive(vs):
    """已排序的整数序列是否严格连续递增 1（顺子/连对/飞机共用）。"""
    return all(vs[i + 1] - vs[i] == 1 for i in range(len(vs) - 1))


def ddz_parse(cards):
    """牌 -> (类型, 主值, 张数)；不是合法牌型返回 None。
    简化：炸弹不作飞机主体拆用；顺子/连对/飞机主体最大到 A（2 和王只能当翼）。"""
    if not cards or len(cards) > 20:
        return None
    if any(not isinstance(c, int) or c < 0 or c > 53 for c in cards):
        return None
    if len(set(cards)) != len(cards):
        return None
    vs = sorted(card_value(c) for c in cards)
    n = len(vs)
    cnt = {}
    for x in vs:
        cnt[x] = cnt.get(x, 0) + 1
    counts = sorted(cnt.values())
    if n == 2 and vs == [16, 17]:
        return ("rocket", 99, 2)
    if n == 4 and counts == [4]:
        return ("bomb", vs[0], 4)
    if n == 1:
        return ("single", vs[0], 1)
    if n == 2 and counts == [2]:
        return ("pair", vs[0], 2)
    if n == 3 and counts == [3]:
        return ("triple", vs[0], 3)
    if n == 4 and counts == [1, 3]:
        return ("triple1", max(k for k, c2 in cnt.items() if c2 == 3), 4)
    if n == 5 and counts == [2, 3]:
        return ("triple2", max(k for k, c2 in cnt.items() if c2 == 3), 5)
    if n == 6 and counts == [1, 1, 4]:
        return ("four2", max(k for k, c2 in cnt.items() if c2 == 4), 6)
    if n == 6 and counts == [2, 4]:
        return ("four2", max(k for k, c2 in cnt.items() if c2 == 4), 6)   # 四带一对（主流口径：4444+55）
    if n == 8 and counts == [2, 2, 4]:
        return ("four2p", max(k for k, c2 in cnt.items() if c2 == 4), 8)
    if n >= 5 and counts == [1] * n and _consecutive(vs) and vs[-1] <= 14:
        return ("straight", vs[0], n)
    if n >= 6 and n % 2 == 0 and counts == [2] * (n // 2):
        ks = sorted(cnt.keys())
        if _consecutive(ks) and ks[-1] <= 14:
            return ("pairseq", ks[0], n)
    triples = sorted(k for k, c2 in cnt.items() if c2 == 3)
    if len(triples) >= 2 and _consecutive(triples) and triples[-1] <= 14:
        m = len(triples)
        rest = n - 3 * m
        if n == 4 * m:
            return ("plane1", triples[0], n)
        if n == 5 * m and rest == 2 * m:
            # 剩下的必须全是对子（飞机带大翼）
            rest_cnt = dict(cnt)
            for k in triples:
                del rest_cnt[k]
            if sorted(rest_cnt.values()) == [2] * (len(rest_cnt)):
                return ("plane2", triples[0], n)
        if n == 3 * m:
            return ("plane", triples[0], n)   # 纯飞机不带翼（333444），TYPE_NAME/beats 早就登记了
    return None


def ddz_beats(last, cur):
    """cur 能否压过 last；(type, value, n) 三元组。"""
    if last is None:
        return True
    if cur[0] == "rocket":
        return True
    if last[0] == "rocket":
        return False
    if cur[0] == "bomb":
        return last[0] != "bomb" or cur[1] > last[1]
    if last[0] == "bomb":
        return False
    return cur[0] == last[0] and cur[2] == last[2] and cur[1] > last[1]


# ---------- 房间与流程 ----------
def ddz_room(code, token, name, pid):
    """新房间骨架（lobby）。hands 按 token 存、底牌单独放，任何 view 都只带自己的手牌。"""
    return {"code": code, "created": time.time(), "activity": time.time(),
            "host": token, "status": "lobby", "phase": None,
            "players": [{"token": token, "name": name, "pass": pid, "score": 0}],
            "dealer": 0, "bids": [], "bidTurn": 0, "bidEndsAt": None,
            "landlord": None, "hands": {}, "bottom": [], "turn": 0,
            "last": None, "lastOwner": None, "passes": 0,
            "mult": 1, "bombCount": 0, "turnEndsAt": None,
            "playsCount": {}, "log": [], "standings": [], "spring": False,
            "_gains": {}, "winners": []}


# 载入兼容契约：旧房间可能缺「后来才加」的字段。值是可变类型时给**工厂**（每次补
# 默认值新建一份，绝不共享同一容器）。host 给 None 只会让 host 标志判 False，安全。
_DDZ_ROOM_DEFAULTS = {
    "host": None, "status": "lobby", "phase": None,
    "players": list, "hands": dict, "bottom": list,
    "dealer": 0, "bids": list, "bidTurn": 0, "bidEndsAt": None,
    "landlord": None, "turn": 0, "last": None, "lastOwner": None, "passes": 0,
    "mult": 1, "bombCount": 0, "turnEndsAt": None,
    "playsCount": dict, "log": list, "standings": list, "spring": False,
    "_gains": dict, "_hardship": dict, "_bets": dict, "winners": list,
    "gameNo": 0, "bet": 0,
}


def ddz_ensure_room(room):
    """旧房间载入兜底：state.json 里的房会跨多次代码更新存活，新代码给房间加字段后，
    旧房缺键在读侧直接下标处 KeyError/500（实锤路径：牌桌 v2 加的 bombCount——
    ddz_on_play 里 `room["bombCount"] += 1`、`room["playsCount"][token]`，旧房打出
    炸弹即 500）。这里按新房间骨架 setdefault 补默认值：只补缺、绝不覆盖已有值，
    玩法数值与接口形状零变化。载入点 = view（所有回包都渲染）+ on_bid/on_play
    （改路径第一站，先于一切字段访问）。"""
    for k, v in _DDZ_ROOM_DEFAULTS.items():
        if k not in room:
            room[k] = v() if callable(v) else v
    return room


def ddz_deal(room, rng):
    """洗牌发牌：3 手 17 张 + 3 底牌，手牌按大到小排好。"""
    deck = list(range(54))
    rng.shuffle(deck)
    seats = [sorted((deck[i * 17:(i + 1) * 17]), key=card_value, reverse=True) for i in range(3)]
    bottom = sorted(deck[51:54], key=card_value, reverse=True)
    room["hands"] = {p["token"]: seats[i] for i, p in enumerate(room["players"])}
    room["bottom"] = bottom
    return seats


def ddz_begin_bid(room, now):
    """进叫分阶段（发牌已完成）。叫分从庄家开始，顺座位轮。"""
    room["phase"] = "bidding"
    room["bids"] = []
    room["bidTurn"] = room["dealer"] % len(room["players"])
    room["bidEndsAt"] = now + BID_SECS
    room["landlord"] = None
    room["last"] = None
    room["lastOwner"] = None
    room["passes"] = 0
    room["mult"] = 1
    room["bombCount"] = 0
    room["spring"] = False
    room["standings"] = []
    room["_gains"] = {}
    room["winners"] = []
    room["log"] = ["第 {} 局：{} 先叫分".format(room.get("gameNo", 1),
                                              room["players"][room["bidTurn"]]["name"])]


def ddz_current(room):
    """当前该行动的人：叫分看 bidTurn、出牌看 turn；座位号越界返回 None。"""
    idx = room["bidTurn"] if room["phase"] == "bidding" else room["turn"]
    if 0 <= idx < len(room["players"]):
        return room["players"][idx]
    return None


def ddz_advance_bid(room, data, now):
    """叫分收尾：三人都表态（或有人叫 3）。有地主 → 收底牌进 playing；全不叫 → 流叫重发。"""
    best = None
    for b in room["bids"]:
        if b["score"] > 0 and (best is None or b["score"] > best[0]):
            best = (b["score"], b["seat"])
    if best is None:
        room["log"].append("流叫，重新发牌")
        room["dealer"] = (room["dealer"] + 1) % len(room["players"])
        ddz_deal(room, random.Random())
        ddz_begin_bid(room, now)
        return
    score, idx = best
    room["landlord"] = idx
    landlord = room["players"][idx]
    room["hands"][landlord["token"]].extend(room["bottom"])
    room["hands"][landlord["token"]].sort(key=card_value, reverse=True)
    room["phase"] = "playing"
    room["turn"] = idx
    room["mult"] = score
    room["playsCount"] = {p["token"]: 0 for p in room["players"]}
    room["turnEndsAt"] = now + TURN_SECS
    room["log"].append("{} {} 分当地主，底牌 {}（{} 倍）".format(
        landlord["name"], score, cards_label(room["bottom"]), score))
    room["bidEndsAt"] = None


def ddz_on_bid(room, data, me, score, now, auto=False):
    """当前叫分者表态：0=不叫，1/2/3=叫分（后叫须更高）。返回错误文案或 None。"""
    ddz_ensure_room(room)                    # 载入兼容契约：改路径先补缺再访问字段
    if room["phase"] != "bidding":
        return "现在不叫分"
    if me["token"] != room["players"][room["bidTurn"]]["token"]:
        return "还没轮到你叫分"
    try:
        score = int(score)
    except (TypeError, ValueError):
        return "叫分得是 0-3"
    if score not in (0, 1, 2, 3):
        return "叫分得是 0-3"
    for b in room["bids"]:
        if b["score"] > 0 and score != 0 and score <= b["score"]:
            return "要叫就比 {} 大，或者不叫".format(b["score"])
    room["bids"].append({"name": me["name"], "score": score, "auto": auto,
                         "seat": room["bidTurn"]})
    if score > 0:
        room["log"].append("{} 叫 {} 分{}".format(me["name"], score, "（代叫）" if auto else ""))
    else:
        room["log"].append("{} 不叫{}".format(me["name"], "（代）" if auto else ""))
    if score == 3 or len(room["bids"]) >= 3:
        ddz_advance_bid(room, data, now)
    else:
        room["bidTurn"] = (room["bidTurn"] + 1) % len(room["players"])
        room["bidEndsAt"] = now + BID_SECS
    return None


def ddz_settle(room, data, winner_token, now):
    """有人打完手牌：出结算、记分（局内 + 站内）、战报、游玩日志。"""
    room["phase"] = "over"
    room["turnEndsAt"] = None
    room["bidEndsAt"] = None
    li = room["landlord"]
    landlord_won = winner_token == room["players"][li]["token"]
    mult = room["mult"]
    room["spring"] = False
    spring = False
    if landlord_won:
        farmers = [p for i, p in enumerate(room["players"]) if i != li]
        if all(len(room["hands"][p["token"]]) == 17 for p in farmers):
            spring = True          # 春天：两农民一张没出
    else:
        if room["playsCount"].get(room["players"][li]["token"], 0) <= 1:
            spring = True          # 反春：地主只出过一手
    if spring:
        mult *= 2
        room["spring"] = True
        room["mult"] = mult
    gains = {}
    hards = {}
    # I-11 下注结算：固定 1:1:2 不乘倍数——地主赢收两农民各 1×底注，输则反向。
    # 先按公式算应收应付，settle_bets 守恒搬运（余额不足按余额扣，不欠账）。
    bet = room.get("bet") or 0
    bets = {}
    if bet:
        # 注意：下注结算走 settle_bets → transfer_clamped，不经过 grant_daily，
        # 所以 DDZ_BID_CAP 这个「每日 10 局」计数管不到带底注的局（见审计报告 G-10）。
        lp = room["players"][li]
        if landlord_won:
            pays = [(p.get("pass"), bet) for p in room["players"]
                    if p is not lp and p.get("pass")]
            recv = [(lp.get("pass"), 2 * bet)]
        else:
            pays = [(lp.get("pass"), 2 * bet)]
            recv = [(p.get("pass"), bet) for p in room["players"]
                    if p is not lp and p.get("pass")]
        bets = settle_bets(data, pays, recv)
    for i, p in enumerate(room["players"]):
        is_winner = landlord_won if i == li else not landlord_won
        pts = (LANDLORD_WIN_PTS if i == li else FARMER_WIN_PTS) if is_winner else 0
        flag = {}
        got = grant_daily(data, p.get("pass"), "dz", DDZ_BID_CAP, pts, out=flag) if pts else 0
        if got:
            gains[p["token"]] = got
            if flag.get("hardship"):
                hards[p["token"]] = True
        rec = pass_record(data, p.get("pass")) if p.get("pass") else None
        if rec:
            if is_winner:
                st_inc(rec, "dz_w" if i == li else "dz_f")
                if spring and p["token"] == winner_token:
                    # 正春（地主赢、两农民没出牌）与反春（地主只出过一手）分开记
                    st_inc(rec, "dz_spring" if i == li else "dz_backspring")
            check_ach(data, p["pass"], rec)
            log_play("ddz", p["pass"], p["name"], "win" if is_winner else "lose", got)
        if is_winner:
            p["score"] = p.get("score", 0) + mult
    room["_gains"] = gains
    room["_hardship"] = hards
    room["_bets"] = bets
    side = "地主" if landlord_won else "农民"
    room["winners"] = [p["name"] for i, p in enumerate(room["players"])
                       if (i == li) == landlord_won]
    room["standings"] = [{"name": p["name"], "score": p.get("score", 0),
                          "role": "地主" if i == li else "农民",
                          "win": (i == li) == landlord_won,
                          "chg": bets.get(p.get("pass"), 0)}
                         for i, p in enumerate(room["players"])]
    winner = next(p for p in room["players"] if p["token"] == winner_token)
    tag = "（春天！）" if spring else ""
    bet_tag = " · 底注 {}".format(room["bet"]) if room.get("bet") else ""
    room["log"].append("终局：{} {} 胜（{} 倍）{}{}".format(winner["name"], side, mult, tag, bet_tag))
    if winner.get("pass"):
        add_report(data, "{} 斗地主{}胜（{} 倍）{}".format(
            winner["name"], side, mult, "春天！" if spring else ""), winner.get("pass"))


def ddz_on_play(room, data, me, cards, now, auto=False):
    """当前出牌者行动：cards=[] 是过（必须有人出过牌才能过）。返回错误文案或 None。"""
    ddz_ensure_room(room)                    # 载入兼容契约：旧房的 bombCount/playsCount 在这后面被直接下标
    if room["phase"] != "playing":
        return "对局不在出牌阶段"
    if me["token"] != room["players"][room["turn"]]["token"]:
        return "还没轮到你出牌"
    hand = room["hands"].get(me["token"]) or []
    if not cards:
        if room["last"] is None:
            return "轮到你出牌，不能过"
        room["log"].append("{} 不要{}".format(me["name"], "（代）" if auto else ""))
        room["passes"] += 1
        if room["passes"] >= 2:
            owner = room["lastOwner"]
            room["last"] = None
            room["passes"] = 0
            room["turn"] = owner
            room["log"].append("都不要，{} 继续".format(room["players"][owner]["name"]))
        else:
            room["turn"] = (room["turn"] + 1) % len(room["players"])
        room["turnEndsAt"] = now + TURN_SECS
        return None
    parsed = ddz_parse(cards)
    if parsed is None:
        return "这不是合法牌型"
    if room["last"] is not None and not ddz_beats(
            (room["last"]["type"], room["last"]["value"], room["last"]["n"]), parsed):
        return "管不上上家的牌"
    for c in cards:
        if c not in hand:
            return "手牌里没有这张"
    for c in cards:
        hand.remove(c)
    t, v, n = parsed
    room["last"] = {"cards": list(cards), "type": t, "value": v, "n": n,
                    "name": me["name"], "token": me["token"]}
    room["lastOwner"] = room["turn"]
    room["passes"] = 0
    room["playsCount"][me["token"]] = room["playsCount"].get(me["token"], 0) + 1
    if t in ("bomb", "rocket"):
        room["mult"] *= 2
        room["bombCount"] += 1
        if t == "rocket":
            # 王炸稀有，单独记生涯次数（炸弹太常见不入成就）
            rec = pass_record(data, me.get("pass")) if me.get("pass") else None
            if rec:
                st_inc(rec, "dz_rocket")
                check_ach(data, me.get("pass"), rec)
        room["log"].append("{} 甩出{}！（{} 倍）".format(me["name"], TYPE_NAME[t], room["mult"]))
    elif not auto:
        room["log"].append("{}：{} {}".format(me["name"], TYPE_NAME[t], cards_label(cards)))
    if not hand:
        ddz_settle(room, data, me["token"], now)
        return None
    room["turn"] = (room["turn"] + 1) % len(room["players"])
    room["turnEndsAt"] = now + TURN_SECS
    return None


def ddz_auto_move(room, data, now):
    """确定性代打（不是 AI）：自由出牌打最小单张；有人压着就过；叫分阶段不叫。"""
    me = ddz_current(room)
    if me is None:
        return False
    if room["phase"] == "bidding":
        return ddz_on_bid(room, data, me, 0, now, auto=True) is None
    if room["phase"] == "playing":
        hand = room["hands"].get(me["token"]) or []
        if room["last"] is None and hand:
            return ddz_on_play(room, data, me, [min(hand, key=card_value)], now, auto=True) is None
        return ddz_on_play(room, data, me, [], now, auto=True) is None
    return False


def ddz_tick(room, data, now):
    """state 轮询的惰性推进：叫分超时/掉线代不叫，出牌超时/掉线代打。
    返回是否有变更（调用方决定是否 save）。"""
    if room["status"] != "playing" or room["phase"] not in ("bidding", "playing"):
        return False
    me = ddz_current(room)
    if me is None:
        return False
    gone = is_gone(me, now)
    timeout = (now > (room["bidEndsAt"] or 0)) if room["phase"] == "bidding" \
        else (now > (room["turnEndsAt"] or 0))
    if gone or timeout:
        return ddz_auto_move(room, data, now)
    return False


def ddz_start(room, now):
    """房主开局（或再来一局）：清分、换庄、发牌、进叫分。"""
    for p in room["players"]:
        p["score"] = 0
    room["gameNo"] = room.get("gameNo", 0) + 1
    room["status"] = "playing"
    room["dealer"] = (room.get("dealer", 0) + 1) % len(room["players"])
    ddz_deal(room, random.Random())
    ddz_begin_bid(room, now)


def ddz_view(r, code, token, now=None, data=None):
    """房间视图：只带自己的手牌；底牌/地主在叫分结束才公开；bid 是公开信息。"""
    now = now or time.time()
    ddz_ensure_room(r)                       # 载入兼容契约：旧房缺新字段先补齐再渲染
    pres = PRESENCE.setdefault(code, {})
    if token:
        beat(pres, code, token)
    prune_members(pres)
    members = pres.get("members", {})
    me = find_player(r, token) if token else None
    li = r.get("landlord")
    hand = sorted((r.get("hands") or {}).get(token) or [], key=card_value, reverse=True)
    cur = ddz_current(r)
    st = {"code": code, "status": r["status"], "phase": r["phase"],
          "host": token == r["host"], "gameNo": r.get("gameNo", 0),
          "bet": r.get("bet", 0),
          "players": [{"name": p["name"], "av": avatar_of(data, p.get("pass")), "pid": p.get("pass") or None,
                       "np": nameplate_of(data, p.get("pass")), "h": honor_of(data, p.get("pass")),
                       "here": p["token"] in members,
                       "left": bool(p.get("left")), "score": p.get("score", 0),
                       "isLandlord": i == li,
                       "ncards": len((r.get("hands") or {}).get(p["token"]) or []),
                       "bid": next((b["score"] for b in r.get("bids", [])
                                    if b.get("seat") == i), None)}
                      for i, p in enumerate(r["players"])],
          "mult": r.get("mult", 1), "bombCount": r.get("bombCount", 0),
          "log": r["log"][-8:], "serverNow": int(now * 1000)}
    if r["phase"] == "bidding":
        st["bidTurnName"] = cur["name"] if cur else ""
        st["bidEndsAt"] = int(r["bidEndsAt"] * 1000) if r.get("bidEndsAt") else None
        st["bids"] = r.get("bids", [])
    if r["phase"] == "playing":
        st["turnName"] = cur["name"] if cur else ""
        st["turnEndsAt"] = int(r["turnEndsAt"] * 1000) if r.get("turnEndsAt") else None
        last = r.get("last")
        st["last"] = {"cards": last["cards"], "name": last["name"], "type": last["type"]} if last else None
    if li is not None:
        st["landlordName"] = r["players"][li]["name"]
        st["bottom"] = r.get("bottom", [])
    if r["phase"] == "over":
        st["standings"] = r.get("standings", [])
        st["winners"] = r.get("winners", [])
        st["spring"] = r.get("spring", False)
    if me:
        st["you"] = {"name": me["name"], "hand": hand,
                     "isLandlord": bool(me and li is not None and
                                        r["players"][li]["token"] == token),
                     "isTurn": bool(cur and r["phase"] in ("bidding", "playing") and
                                    cur["token"] == token),
                     "n": len(hand)}
        if r["phase"] == "over":
            st["myGain"] = (r.get("_gains") or {}).get(token, 0)
            st["myHardship"] = bool((r.get("_hardship") or {}).get(token))
    return st


# ---------- 路由（I-04 批次 A 自 app.py if-chain 迁入；create/join/start 走 gq.rooms 牌桌壳） ----------

def ddz_bid(h, payload):
    """路由：叫分。整个「读 state → 改 → 存」都在 LOCK 内，避免两个请求交错改同一房间。"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "ddz", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        now = time.time()
        err = ddz_on_bid(room, data, me, payload.get("score", 0), now)
        if err:
            h._json({"error": err}, 400)
            return
        room["activity"] = now
        save_state(data)
        h._json({"state": ddz_view(room, code, token, now, data=data)})
    return


def ddz_play(h, payload):
    """路由：出牌（cards=[] 表示过）。牌型/是否管得上/手牌有没有，全部在 ddz_on_play 里校验。"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    cards = payload.get("cards")
    if not isinstance(cards, list):
        h._json({"error": "cards 得是牌号数组"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "ddz", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        now = time.time()
        err = ddz_on_play(room, data, me, cards, now)
        if err:
            h._json({"error": err}, 400)
            return
        room["activity"] = now
        save_state(data)
        h._json({"state": ddz_view(room, code, token, now, data=data)})
    return


_routes = shared_room_shell("ddz", "斗地主", DDZ_PLAYER_MAX, ddz_room, ddz_start)
_routes["bid"] = ddz_bid
_routes["play"] = ddz_play


# ---------- 段位（I-04 批次 C 自 gq/points.py 随游戏迁入） ----------
DDZ_TIERS = ((30, "赌圣"), (15, "牌桌霸主"), (8, "顺子猎人"), (3, "叫分新手"), (0, "刚摸牌"))

def ddz_tier(wins):
    """段位按「地主胜 + 农民胜」的总胜场（dz_w + dz_f）。"""
    for th, name in DDZ_TIERS:
        if wins >= th:
            return name
    return "刚摸牌"

register("ddz", tier_fn=ddz_tier, routes=_routes, view=ddz_view, tick=ddz_tick, room_game=True, max_players=DDZ_PLAYER_MAX)
