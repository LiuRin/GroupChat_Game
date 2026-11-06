# -*- coding: utf-8 -*-
"""gq.rooms -- 系统层·连接与房间基建（I-04 批次 A 自 app.py / gq.games 收编，纯搬家零漂移）

系统面成员见 docs/SYSTEM.md；游戏模块只准 import gq.{auth,store,points,playlog,rooms,registry}
白名单（validate.py 强制）。本模块三层内容：

  1. 在线心跳（原 gq/games/__init__.py 搬出，gq/games 以 re-export 兼容旧 import）：
     轮询即心跳，页面关闭翻 left 位，只存内存——没必要每 1.5 秒为每个玩家写一次 state.json
  2. 共享房基建（原 app.py 383–493 搬出）：data[game]["rooms"] 的 CRUD、房号分配、TTL 回收、
     断线宽限与房主移交。gomoku 的专用变体（gomoku_rooms/clean_rooms 等）仍在 app.py，B 批随迁。
  3. 牌桌路由壳 shared_room_shell：create/join/start 的标准实现（原 app.py ddz/mj 三段逐字
     参数化），断线宽限 / 观战 / 房主移交 / 满员观战语义随壳走。UNO / 拼大小直接领用，
     玩法专属动作（如 ddz 的 bid/play）在各自模块里另写路由挂进注册表。
"""
import random
import time
import uuid

from gq.auth import pass_id
from gq.points import pass_record
from gq.registry import GAMES, ROOM_GAMES
from gq.store import LOCK, load_state, save_state

# ---------- 常量（原 app.py 顶部常量区，随函数一起搬家） ----------
MAX_NAME = 16  # I-24：12→16（群友吐槽放不下名字；服务端截断与前端 maxlength 同步）
# lifecycle: polls are heartbeats, so a room only dies after everyone has been
# away for the TTL. gomoku keeps its board longer (turn-based, worth resuming);
# the synchronous games reclaim a dead match instead of reviving ghosts.
SHARED_LOBBY_TTL = 10 * 60
SHARED_PLAYING_TTL = 5 * 60
DUEL_PLAYING_TTL = 2 * 60
PRESENCE_TTL = 20       # heartbeat freshness for "someone is still here"
ROOM_ACTIVE_WINDOW = 90  # 大厅判定「房里还有人」的宽限：超过就没有心跳了
GAME_CAP = 16
PASSIVE_GRACE = 60   # an accidental disconnect keeps its seat/host for a minute

# ---------- 1. 在线心跳（连接层） ----------
# room code -> {"black"/"white": last poll ts, "leftB"/"leftW": left ts (0 = here),
#               "specs": {token: {"name": str, "seen": ts, "chatAt": ts}},
#               "chatB"/"chatW": last chat ts, "chat": [{"n": name, "t": text}]}
PRESENCE = {}


def find_player(room, token):
    return next((p for p in room["players"] if p["token"] == token), None)


def is_gone(p, now=None):
    # a player is truly gone once they left with no grace (active exit) or with
    # an expired one (passive disconnect); inside the grace they still count
    if not p or not p.get("left"):
        return False
    return (now or time.time()) >= (p.get("grace_until") or 0)


def beat(pres, code, token):
    pres.setdefault("members", {})[token] = time.time()


def prune_members(pres):
    members = pres.get("members", {})
    now = time.time()
    for k in [k for k, v in members.items() if now - v > 20]:
        del members[k]


# ---------- 2. 共享房基建 ----------
def room_last_seen(room, code):
    # action time plus player heartbeats. Spectator polls do NOT keep a room
    # alive: if both seats are gone, the room should eventually be reclaimed.
    pres = PRESENCE.get(code) or {}
    last = room.get("activity", 0) or 0
    for key in ("black", "white"):
        last = max(last, pres.get(key) or 0)
    for ts in (pres.get("members") or {}).values():
        last = max(last, ts or 0)
    return last


def game_rooms(data, game):
    store = data.setdefault(game, {})
    if not isinstance(store, dict):
        store = data[game] = {}
    rooms = store.setdefault("rooms", {})
    if not isinstance(rooms, dict):
        rooms = store["rooms"] = {}
    return rooms


def all_taken_codes(data):
    taken = set(game_rooms(data, "gomoku").keys())
    for game in ROOM_GAMES:
        taken.update(game_rooms(data, game).keys())
    return taken


def alloc_code(data):
    taken = all_taken_codes(data)
    for _ in range(50):
        cand = str(random.randint(1000, 9999))
        if cand not in taken:
            return cand
    return None


def shared_ttl(game, room):
    # lobby / finished rooms linger so people can regroup; a live synchronous
    # match is reclaimed quickly once everyone has gone offline.
    if room.get("status") in ("lobby", "over", "results"):
        return SHARED_LOBBY_TTL
    ent = GAMES.get(game)
    if ent and ent.get("playing_ttl"):
        return ent["playing_ttl"]
    return DUEL_PLAYING_TTL if game == "duel" else SHARED_PLAYING_TTL


def shared_expired(game, room, code, now=None):
    return (now or time.time()) - room_last_seen(room, code) > shared_ttl(game, room)


def clean_game_rooms(rooms, game):
    now = time.time()
    # 推导式里只能用推导式自己的 k：曾错写成引用外层待赋值的 code，
    # 房间列表一非空就 UnboundLocalError（潜伏 bug，首次建卧底房时引爆）
    for k in [k for k, r in rooms.items() if shared_expired(game, r, k, now)]:
        del rooms[k]
        PRESENCE.pop(k, None)
    while len(rooms) > GAME_CAP:
        oldest = min(rooms, key=lambda k: rooms[k].get("activity", 0))
        del rooms[oldest]
        PRESENCE.pop(oldest, None)


def live_shared_room(data, game, code):
    rooms = game_rooms(data, game)
    room = rooms.get(code)
    if room is not None and shared_expired(game, room, code):
        del rooms[code]
        PRESENCE.pop(code, None)
        save_state(data)
        return None
    return room


def last_active_token(room, code):
    # host handover: prefer someone still polling, then the most recently seen
    # non-left player; never hand the room to a ghost
    pres = PRESENCE.get(code) or {}
    members = pres.get("members") or {}
    now = time.time()
    cands = [p for p in room["players"] if not p.get("left")]
    if not cands:
        return None
    online = [p for p in cands if now - (members.get(p["token"]) or 0) <= PRESENCE_TTL]
    return max(online or cands, key=lambda p: members.get(p["token"], 0))["token"]


def resume_player(p, room, now=None, force=False):
    # a token coming back inside the grace undoes a passive leave, host included.
    # active exits carry no grace, so they never resume -- unless the caller passes
    # force=True (fixed-seat card tables reclaiming a live hand, see I-07).
    now = now or time.time()
    if not p or not p.get("left") or (is_gone(p, now) and not force):
        return False
    p.pop("left", None)
    p.pop("left_at", None)
    p.pop("grace_until", None)
    if p.pop("was_host", False):
        room["host"] = p["token"]
    return True


def settle_shared_room(data, game, room, code, now=None):
    # walk-audit hook: expired passive leaves become final here. live spy/draw
    # rows stay so vote/painter indices never shift; lobby/finished/duel rows drop
    now = now or time.time()
    gone = [p for p in room["players"] if is_gone(p, now)]
    if not gone:
        return False
    gone_tokens = {p["token"] for p in gone}
    changed = False
    hard = room["status"] in ("lobby", "over", "results") or (
        game == "duel" and room["status"] in ("armed", "playing"))
    if hard:
        room["players"] = [p for p in room["players"] if p["token"] not in gone_tokens]
        changed = True
    if room.get("host") in gone_tokens:
        nxt = last_active_token(room, code)
        if nxt and nxt != room["host"]:
            room["host"] = nxt
            changed = True
    return changed


# ---------- 3. 牌桌路由壳 ----------
def shared_room_shell(game, display, seats, factory, start_fn):
    """牌桌游戏共用的 create/join/start 路由壳，fn(h, payload) 签名（h 即 HTTP handler，
    回包 h._json——与 mem/mn/hb 同约定，C 批换 ctx）。

    game     注册表里的游戏名（也决定 state.json 里的 rooms 挂载键）
    display  只进「N 个人还差 X」这类文案
    seats    座位数：满了或在局中进来 = 观战
    factory  (code, token, name, pid) -> room dict
    start_fn (room, now) 开局（发牌 / 起手），由模块提供——
             注意别叫 start，曾与内层路由函数同名遮蔽成递归（I-04 批次 A 实流抽查抓到）
    """
    def create(h, payload):
        name = str(payload.get("name", "")).strip()[:MAX_NAME]
        if not name:
            h._json({"error": "先起个名字"}, 400)
            return
        with LOCK:
            data = load_state()
            rooms = game_rooms(data, game)
            clean_game_rooms(rooms, game)
            code = alloc_code(data)
            if not code:
                h._json({"error": "房间号抽不出来了，再试一次"}, 400)
                return
            token = uuid.uuid4().hex
            pid0 = pass_id(payload)
            if pid0:
                pass_record(data, pid0)["name"] = name
            rooms[code] = factory(code, token, name, pid0)
            save_state(data)
            h._json({"room": code, "token": token,
                     "state": GAMES[game]["view"](rooms[code], code, token, data=data)})
        return

    def join(h, payload):
        name = str(payload.get("name", "")).strip()[:MAX_NAME]
        code = str(payload.get("room", "")).strip()
        tok = str(payload.get("token", ""))
        if not name:
            h._json({"error": "先起个名字"}, 400)
            return
        with LOCK:
            data = load_state()
            room = live_shared_room(data, game, code)
            if room is None:
                h._json({"error": "房间不存在，或已经过期"}, 404)
                return
            me = find_player(room, tok) if tok else None
            if me:
                now = time.time()
                # 本壳只服务固定座位牌桌（目前 ddz/mj）：本局手牌跟着座位存在
                # room["hands"] 里，局中退出若不给重进宽限，人会永久卡成观战位、
                # 座位从此只被代打（I-07）。凭原 token 回来一律续坐到本局结束，
                # 真正清座交给 start() 的「再来一局」按 left 位处理。
                # phase=over / status!=playing 时保持原语义，不复活已结束的对局。
                live_hand = room["status"] == "playing" and room.get("phase") != "over"
                if not is_gone(me, now) or live_hand:
                    if resume_player(me, room, now, force=live_hand):
                        room["activity"] = now
                        save_state(data)
                    h._json({"room": code, "token": tok, "state": GAMES[game]["view"](room, code, tok, now, data=data)})
                    return
                if room["status"] == "lobby":
                    room["players"] = [p for p in room["players"] if p is not me]
                    save_state(data)
                else:
                    h._json({"spectator": True, "room": code, "state": GAMES[game]["view"](room, code, None, now, data=data)})
                    return
            # 满了或在局中进来 = 观战
            if room["status"] != "lobby" or len(room["players"]) >= seats:
                h._json({"spectator": True, "room": code, "state": GAMES[game]["view"](room, code, None, data=data)})
                return
            token = uuid.uuid4().hex
            pid0 = pass_id(payload)
            if pid0:
                pass_record(data, pid0)["name"] = name
            room["players"].append({"token": token, "name": name, "pass": pid0, "score": 0})
            room["activity"] = time.time()
            save_state(data)
            h._json({"room": code, "token": token, "state": GAMES[game]["view"](room, code, token, data=data)})
        return

    def start(h, payload):
        code, token = str(payload.get("room", "")), str(payload.get("token", ""))
        with LOCK:
            data = load_state()
            room = live_shared_room(data, game, code)
            me = find_player(room, token) if room else None
            if room is None or me is None:
                h._json({"error": "房间不存在，或你不在座位上"}, 404)
                return
            if room["status"] != "lobby" and room.get("phase") != "over":
                h._json({"error": "对局已经开始了"}, 400)
                return
            if token != room["host"]:
                h._json({"error": "等房主开局"}, 403)
                return
            now = time.time()
            if room.get("phase") == "over":
                # 再来一局：真正离开的人不再占座
                room["players"] = [p for p in room["players"] if not p.get("left")]
                if room["host"] not in {p["token"] for p in room["players"]}:
                    nxt = last_active_token(room, code)
                    if nxt:
                        room["host"] = nxt
            alive = [p for p in room["players"] if not p.get("left")]
            if len(alive) < seats:
                h._json({"error": "{}要 {} 个人，还差 {}".format(display, seats, seats - len(alive))}, 400)
                return
            room["players"] = alive
            start_fn(room, now)
            room["activity"] = now
            save_state(data)
            h._json({"state": GAMES[game]["view"](room, code, token, now, data=data)})
        return

    return {"create": create, "join": join, "start": start}
