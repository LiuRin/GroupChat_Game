import hashlib
import hmac
import json
import math
import os
import random
import re
import threading
import time
import uuid
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from gq.auth import (ACCESS_CODE, AUTH_FAILS, AUTH_LOCK, AUTH_MAX_FAILS, GATE_SIG,
                     PBKDF2_ITERS, SECRET, gate_cookie_ok, gate_note_fail,
                     gate_note_ok, gate_throttled, hash_pw, pass_id, sign, valid_uid)
from gq.games import (PRESENCE, beat, find_player, is_gone, prune_members)
from gq.games import memory as mem
from gq.games import mines as mn
from gq.games import hongbao as hb
from gq.games.draw import (draw_advance, draw_begin_picking, draw_end_round,
                           draw_next_painter, draw_on_guess, draw_pick_word,
                           draw_setup_game, draw_tick, draw_view)
from gq.games.ddz import (ddz_begin_bid, ddz_current, ddz_deal, ddz_on_bid,
                          ddz_on_play, ddz_room, ddz_settle, ddz_start,
                          ddz_tick, ddz_view)
from gq.games.mj import mj_act, mj_room, mj_start_game, mj_tick, mj_view
from gq.playlog import log_play
from gq.points import (ACH_DEFS, DRAW_TIERS, DUEL_TIERS, GK_TIERS, MJ_TIERS,
                       RXR_TIERS, SPY_TIERS, add_report, check_ach, ddz_tier,
                       draw_tier, duel_tier, gomoku_tier, grant_daily,
                       grant_solo, mj_tier, pass_display, pass_record,
                       report_fix_names, rx_tier, spy_tier, st_inc, st_max,
                       st_min)
from gq.store import (LOCK, PERSONALITIES, QUESTIONS_DATA, ROOT, STICKER_DATA,
                      STICKER_IDS, STICKER_LABELS, STICKER_POOL, STICKERS, STATE,
                      TYPES_DATA, VALID_CARDS, load_state, load_words, next_id,
                      normalize, save_state, today)

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8787"))
MAX_MESSAGE = 140
MAX_COMMENT = 140
MAX_NAME = 12
MAX_BOARD = 200
MAX_SCORES = 300
GOMOKU_N = 15
# lifecycle: polls are heartbeats, so a room only dies after everyone has been
# away for the TTL. gomoku keeps its board longer (turn-based, worth resuming);
# the synchronous games reclaim a dead match instead of reviving ghosts.
GOMOKU_TTL = 3 * 3600
SHARED_LOBBY_TTL = 10 * 60
SHARED_PLAYING_TTL = 5 * 60
DUEL_PLAYING_TTL = 2 * 60
PRESENCE_TTL = 20       # heartbeat freshness for "someone is still here"
ROOM_ACTIVE_WINDOW = 90  # 大厅判定「房里还有人」的宽限：超过就没有心跳了
MAX_ROOMS = 24
# presence & chat are ephemeral: polls double as heartbeats, page-close flips a left flag.
# kept in memory only -- no reason to hit state.json every 1.5s per player
SPEC_TTL = 20        # spectator dropped from the list after this long without a poll
TAKEOVER_STALE = 60  # a seat this quiet (or left-flagged) can be taken over
PASSIVE_GRACE = 60   # an accidental disconnect keeps its seat/host for a minute
CHAT_MAX = 30
CHAT_COOLDOWN = 2.0
CHAT_MAXLEN = 50

MIME = {
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}

# static serving is a whitelist: state.json / app.py / validate.py / the word
# banks must never be downloadable, so anything not listed here is a plain 404
STATIC_EXACT = {"index.html"}
STATIC_DIRS = {"vendor", "stickers"}
STATIC_DATA = {"questions.json", "personalities.json", "trivia.json"}


def static_allowed(rel):
    parts = rel.replace("\\", "/").split("/")
    if ".." in parts:
        return False    # vendor/../state.json 这类三层穿越，路径检查拦不住
    if len(parts) == 1 and parts[0] in STATIC_EXACT:
        return True
    if len(parts) == 2 and parts[1] and parts[0] in STATIC_DIRS:
        return True
    if len(parts) == 3 and parts[0] == "vendor" and parts[1] and parts[2]:
        return True     # vendor/mahjong/1m.svg：牌面这类静态资源包（仍禁 ..）
    if len(parts) == 2 and parts[0] == "data" and parts[1] in STATIC_DATA:
        return True
    return False


TOKENS = {}
LAST_SUBMIT = [0.0]
LAST_TEXT = [""]


RATES = (("SSR", .05), ("SR", .18), ("R", .32), ("N", .45))
DUPE_REFUND = {"N": 2, "R": 5, "SR": 10, "SSR": 20}
GACHA_COST = {1: 20, 10: 180}
GK_AWARD = {"win": 15, "draw": 8, "lose": 3}
GK_DAILY = 5
RX_DAILY = 10
RX_TIERS = ((250, 10), (400, 7), (10 ** 9, 4))
QUIZ_AWARD = 10
VISIT_AWARD = 5

# anything unauthenticated gets this, byte-identical on every path: a generic
# nginx-style 401 with zero fingerprint of what is behind the door.
DENIED_HTML = (
    "<html>\r\n"
    "<head><title>401 Authorization Required</title></head>\r\n"
    "<body>\r\n"
    "<center><h1>401 Authorization Required</h1></center>\r\n"
    "<hr><center>nginx</center>\r\n"
    "</body>\r\n"
    "</html>\r\n"
)

# ---------- scanner log ----------
# unauthenticated hits (401 / correct ?k= / throttled) go to access.log as JSONL,
# one line each: bots and port scanners show up with ip / ua / what they probed.
# authenticated requests are only counted in memory -- browsers poll the state
# api every second, per-request lines would drown the interesting stuff.
# rotates to access.log.1 at SCAN_LOG_MAX; never enters git (*.log ignored).
SCAN_LOG = os.path.join(ROOT, "access.log")
SCAN_LOG_OLD = os.path.join(ROOT, "access.log.1")
SCAN_LOG_MAX = 5 * 1024 * 1024
_scan_lock = threading.Lock()
_scan_seen = {"ok": 0}  # authenticated request counter (since process start)


def scan_note(ip, method, raw_path, status, k="", ua=""):
    rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "ip": ip, "m": method,
           "path": raw_path[:160], "st": status}
    if k:
        rec["k"] = k[:32]
    if ua:
        rec["ua"] = ua[:160]
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    with _scan_lock:
        try:
            if os.path.exists(SCAN_LOG) and os.path.getsize(SCAN_LOG) > SCAN_LOG_MAX:
                os.replace(SCAN_LOG, SCAN_LOG_OLD)
        except OSError:
            pass
        try:
            with open(SCAN_LOG, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass  # logging must never take the site down


def scan_count_ok():
    with _scan_lock:
        _scan_seen["ok"] += 1


def week_key():
    y, w, _ = date.today().isocalendar()
    return "%04d-W%02d" % (y, w)


def pick_rarity():
    r, acc = random.random(), 0.0
    for name, rate in RATES:
        acc += rate
        if r < acc:
            return name
    return "N"


def grade_quiz(answers):
    # mirrors the client grading so a claimed quiz completion can be checked;
    # lanes/types are read from the live data files (the quiz rewrite may change both)
    score, last = {}, {}
    for q, pick in zip(QUESTIONS_DATA, answers):
        dims = q["options"][pick]["dims"]
        for d in dims:
            score[d] = score.get(d, 0) + 1
        last[q["lane"]] = dims[0]
    lanes = sorted(set(q["lane"] for q in QUESTIONS_DATA))
    out = {}
    for lane in lanes:
        pool = [t["id"] for t in TYPES_DATA if t.get("lane") == lane]
        if not pool:
            continue
        best = max(score.get(k, 0) for k in pool)
        winners = [k for k in pool if score.get(k, 0) == best]
        lid = last.get(lane)
        out[lane] = lid if len(winners) > 1 and lid in winners else winners[0]
    return out


def public_feed(data):
    # Home only sees chit-chat: messages that did not claim any type.
    # Type-claim messages stay behind /api/board so the wall is not spoiled.
    return [m for m in data["messages"] if not m.get("card")]


def ranked(scores):
    best = {}
    for s in scores:
        if not isinstance(s, dict):
            continue
        name = str(s.get("name", "")).strip()
        ms = s.get("ms")
        if not name or not isinstance(ms, (int, float)) or isinstance(ms, bool):
            continue
        ms = int(ms)
        if name not in best or ms < best[name]:
            best[name] = ms
    out = [{"name": k, "ms": v} for k, v in best.items()]
    out.sort(key=lambda x: x["ms"])
    return out


def too_soon(text):
    now = time.time()
    if text == LAST_TEXT[0] and now - LAST_SUBMIT[0] < 10:
        return True
    LAST_TEXT[0] = text
    LAST_SUBMIT[0] = now
    return False


# ---------- gomoku ----------
# rooms live in state.json like everything else; tokens sit inside each room
def gomoku_rooms(data):
    store = data.setdefault("gomoku", {})
    if not isinstance(store, dict):
        store = data["gomoku"] = {}
    rooms = store.setdefault("rooms", {})
    if not isinstance(rooms, dict):
        rooms = store["rooms"] = {}
    return rooms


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


def gomoku_expired(room, code, now=None):
    return (now or time.time()) - room_last_seen(room, code) > GOMOKU_TTL


def clean_rooms(rooms):
    now = time.time()
    for code in [k for k, r in rooms.items() if gomoku_expired(r, k, now)]:
        del rooms[code]
        PRESENCE.pop(code, None)
    while len(rooms) > MAX_ROOMS:
        oldest = min(rooms, key=lambda k: rooms[k].get("activity", 0))
        del rooms[oldest]
        PRESENCE.pop(oldest, None)


def live_gomoku_room(data, code):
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
    now = time.time()
    return {
        "created": now, "activity": now,
        "black": uuid.uuid4().hex, "blackName": name,
        "white": None, "whiteName": "",
        "turn": "black",
        "board": [[0] * GOMOKU_N for _ in range(GOMOKU_N)],
        "last": None, "status": "waiting",
        "winner": None, "winline": None, "moves": 0,
    }


def public_room(r):
    # tokens never leave the server; spectators read the same view
    return {
        "code": r["code"], "status": r["status"], "turn": r["turn"],
        "board": r["board"], "last": r["last"], "winner": r["winner"],
        "winline": r["winline"], "moves": r["moves"],
        "blackName": r["blackName"], "whiteName": r["whiteName"],
        "whiteIn": bool(r["white"]),
    }


def win_line(board, r, c):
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
    # seats are resources: stepped-down/never-filled (state) or runaway (presence).
    # the old "white hasnt joined yet" carve-out only ever fired for a seat that a
    # player had stepped down from (spectators only exist in full rooms), and it
    # locked a stepped-down white out of taking their own seat back -- so it is gone
    seat_tok = room["black"] if color == "black" else room["white"]
    if seat_tok is None:
        return True
    if pres.get("leftB" if color == "black" else "leftW"):
        return True
    seen = pres.get(color)
    if seen is not None:
        return now - seen >= TAKEOVER_STALE
    # PRESENCE is empty after a restart: fall back to the persisted last action,
    # but never hand a fresh room's seat away in its first minute
    last = max(room.get("activity") or 0, room.get("created") or 0)
    return now - last >= TAKEOVER_STALE


def room_view(r, code, token=""):
    # one shape for every gomoku response: public state + live presence extras.
    # an authenticated token (seat or spectator tag) doubles as heartbeat here
    now = time.time()
    pres = PRESENCE.setdefault(code, {})
    specs = pres.setdefault("specs", {})
    st = public_room(r)
    if token and token == r["black"]:
        pres["black"] = now
        pres["leftB"] = 0
        st["you"] = "black"
    elif token and token == r["white"]:
        pres["white"] = now
        pres["leftW"] = 0
        st["you"] = "white"
    elif token and token in specs:
        specs[token]["seen"] = now
        st["you"] = "spec"
    for k in [k for k, v in specs.items() if now - v.get("seen", 0) > SPEC_TTL]:
        del specs[k]
    st["specs"] = [v["name"] for v in specs.values()][:20]
    st["takeable"] = {"black": seat_takeable(r, pres, "black", now),
                      "white": seat_takeable(r, pres, "white", now)}
    st["chat"] = pres.get("chat", [])
    b_seen, w_seen = pres.get("black"), pres.get("white")
    st["blackSeen"] = int(now - b_seen) if b_seen else None
    st["whiteSeen"] = int(now - w_seen) if w_seen else None
    # ceil so a leave is visible on the very next poll, not a second later
    st["blackLeft"] = math.ceil(now - pres["leftB"]) if pres.get("leftB") else 0
    st["whiteLeft"] = math.ceil(now - pres["leftW"]) if pres.get("leftW") else 0
    return st


# ---------- shared room layer for spy / draw / duel ----------
# same patterns as gomoku (codes, presence, ttl), separate namespaces so the
# battle-tested gomoku code stays untouched
GAME_CAP = 16
SPY_DESC_SECS = 90   # describe-phase countdown; expiry force-opens the round
SPY_VOTE_SECS = 60   # same for voting; non-voters count as abstain

def game_rooms(data, game):
    store = data.setdefault(game, {})
    if not isinstance(store, dict):
        store = data[game] = {}
    rooms = store.setdefault("rooms", {})
    if not isinstance(rooms, dict):
        rooms = store["rooms"] = {}
    return rooms


def all_taken_codes(data):
    taken = set(gomoku_rooms(data).keys())
    for game in ("spy", "draw", "duel", "ddz", "mj"):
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


def resume_player(p, room, now=None):
    # a token coming back inside the grace undoes a passive leave, host included.
    # active exits carry no grace, so they never resume
    now = now or time.time()
    if not p or not p.get("left") or is_gone(p, now):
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


def tiers_view(st):
    # 档案页段位总览：旧五件 + 新四件（记忆三件按生涯最高，扫雷按已有最佳难度的那档）
    msec, mdiff = st.get("mines_best_inter"), "inter"
    if msec is None and st.get("mines_best_beg") is not None:
        msec, mdiff = st["mines_best_beg"], "beg"
    if msec is None and st.get("mines_best_exp") is not None:
        msec, mdiff = st["mines_best_exp"], "exp"
    return {"gomoku": gomoku_tier(st.get("gk_w", 0)),
            "duel": duel_tier(st.get("duel_best")),
            "spy": spy_tier(st.get("sp_w", 0)),
            "draw": draw_tier(st.get("dw_g", 0)),
            "rx": rx_tier(st.get("rx_best")),
            "ddz": ddz_tier(st.get("dz_w", 0) + st.get("dz_f", 0)),
            "mj": mj_tier(st.get("mj_1", 0)),
            "chimp": mem.tier("chimp", st.get("chimp_best") or 0),
            "num": mem.tier("num", st.get("num_best") or 0),
            "seq": mem.tier("seq", st.get("seq_best") or 0),
            "mines": mn.tier(msec, mdiff)}


def board_view(data, msgs):
    # messages/comments store the author's pass id; the display name is
    # resolved at read time, so registering or renaming updates old entries too
    out = []
    for m in msgs:
        m = dict(m)
        m["name"] = pass_display(data, m.get("pid"))
        cs = m.get("comments")
        if cs:
            m["comments"] = [dict(c, name=pass_display(data, c.get("pid"))) for c in cs]
        out.append(m)
    return out


# ---------- duel (手速对决) ----------
def duel_finalize(room, data):
    now = time.time()
    if room["status"] != "armed":
        return
    active = [p for p in room["players"] if not is_gone(p)]
    all_in = bool(active) and all(p["token"] in room["clicks"] for p in active)
    if not all_in and now < room["goAt"] + 6:
        return
    entries = []
    gains = {}  # token -> 本局实际入账（grant_daily 可能被每日上限砍掉）
    for p in room["players"]:
        c = room["clicks"].get(p["token"])
        entries.append({"name": p["name"], "pass": p.get("pass"), "token": p["token"],
                        "ms": int((c["t"] - room["goAt"]) * 1000) if c else None,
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
            granted = grant_daily(data, e["pass"], "du", 10, pts)
            if granted:
                gains[e["token"]] = gains.get(e["token"], 0) + granted
    room["_gains"] = gains  # 结算入账，view 按 token 下发 myGain，前端只在状态转换时弹一次
    for e in entries:
        if e.get("pass") and e.get("rank") and not e["foul"]:
            st_min(pass_record(data, e["pass"]), "duel_best", e["ms"])
    champ = next((e for e in entries if e.get("rank") == 1), None)
    if champ:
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


def duel_view(r, code, token):
    now = time.time()
    pres = PRESENCE.setdefault(code, {})
    if token:
        beat(pres, code, token)
    prune_members(pres)
    members = pres.get("members", {})
    st = {"code": r["code"], "status": r["status"], "round": r["round"],
          "results": r.get("results"),
          "players": [{"name": p["name"], "here": p["token"] in members,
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


# ---------- spy (谁是卧底) ----------
def spy_alive(room):
    return [p for p in room["players"] if p["alive"]]


def spy_active(room):
    # players who are still in the round: alive AND not explicitly left
    return [p for p in spy_alive(room) if not p.get("left")]


def spy_check_over(room, data):
    alive = spy_alive(room)
    spies = [p for p in alive if p["role"] == "spy"]
    civs = [p for p in alive if p["role"] == "civilian"]
    if not spies:
        room["winner"] = "civilian"
    elif len(spies) >= len(civs):
        room["winner"] = "spy"
    if room["winner"]:
        room["status"] = "over"
        room["phase"] = None
        room["log"].append("胜负分晓：{}获胜！".format("平民" if room["winner"] == "civilian" else "卧底"))
        for p in room["players"]:
            win = (p["role"] == "civilian") if room["winner"] == "civilian" else (p["role"] == "spy")
            pts = 8 if room["winner"] == "civilian" else (12 if room["winner"] == "spy" else 0)
            if not win:
                pts = 2
            granted = grant_daily(data, p.get("pass"), "sp", 5, pts)
            if granted and p.get("token"):
                room.setdefault("_gains", {})[p["token"]] = granted
            if p.get("pass"):
                rec = pass_record(data, p["pass"])
                st_inc(rec, "sp_n")
                if win:
                    st_inc(rec, "sp_w")
                log_play("spy", p["pass"], p["name"], "win" if win else "lose", pts)
        if room["winner"] == "civilian":
            spy_names = "、".join(p["name"] for p in room["players"] if p["role"] == "spy")
            add_report(data, "群友合力揪出了卧底 {}".format(spy_names))
        else:
            alive_spies = "、".join(p["name"] for p in room["players"] if p["role"] == "spy" and p["alive"])
            add_report(data, "卧底 {} 笑到了最后".format(alive_spies))
        for p in room["players"]:
            if p.get("pass"):
                check_ach(data, p["pass"], pass_record(data, p["pass"]))


def spy_advance(room, data):
    # one funnel for "everyone described" / "everyone voted" transitions;
    # players who left mid-match must not hold the round hostage
    active = spy_active(room)
    if room["phase"] == "describe" and active and all(p["token"] in room["desc"] for p in active):
        room["revealed"] = True
        room["phase"] = "vote"
        room["votes"] = {}
        room["missed"] = []
        room["deadline"] = time.time() + SPY_VOTE_SECS
    if room["phase"] == "vote" and active and all(p["token"] in room["votes"] for p in active):
        tally = {}
        for t in room["votes"].values():
            if t != "abstain":
                tally[t] = tally.get(t, 0) + 1
        leaders = [t for t, c in tally.items() if c == max(tally.values())] if tally else []
        if len(leaders) == 1:
            out = find_player(room, leaders[0])
            out["alive"] = False
            room["log"].append("第 {} 轮：{} 被放逐——{}".format(
                room["round"], out["name"], "是卧底！" if out["role"] == "spy" else "其实不是卧底"))
        else:
            room["log"].append("第 {} 轮：平票，无人放逐".format(room["round"]))
        spy_check_over(room, data)
        if room["status"] != "over":
            room["round"] += 1
            room["phase"] = "describe"
            room["desc"] = {}
            room["revealed"] = False
            room["votes"] = {}
            room["missed"] = []
            room["deadline"] = time.time() + SPY_DESC_SECS


def spy_tick(room, data):
    # lazy enforcement on every state poll: dissolve shrunken rooms, force-open
    # stalled phases. returns True when the room changed (caller must save)
    if room["status"] != "playing":
        return False
    if len(spy_active(room)) < 3:
        room["status"] = "over"
        room["phase"] = None
        room["winner"] = None
        room["deadline"] = 0
        room["log"].append("在场人数不足 3 人，本局解散（不计积分）")
        return True
    dl = room.get("deadline") or 0
    if not dl or time.time() < dl:
        return False
    if room["phase"] == "describe":
        missing = [p for p in spy_active(room) if p["token"] not in room.get("desc", {})]
        room["missed"] = [p["token"] for p in missing]
        room["revealed"] = True
        room["phase"] = "vote"
        room["votes"] = {}
        room["log"].append("第 {} 轮超时{}，直接进投票".format(
            room["round"], "（未提交：{}）".format("、".join(p["name"] for p in missing)) if missing else ""))
        room["deadline"] = time.time() + SPY_VOTE_SECS
        return True
    if room["phase"] == "vote":
        for p in spy_active(room):
            room["votes"].setdefault(p["token"], "abstain")
        room["log"].append("第 {} 轮投票超时，未投的按弃权".format(room["round"]))
        spy_advance(room, data)  # completes the tally; next round re-arms the deadline
        return True
    return False


def spy_view(r, code, token):
    pres = PRESENCE.setdefault(code, {})
    if token:
        beat(pres, code, token)
    prune_members(pres)
    members = pres.get("members", {})
    over = r["status"] == "over"
    me = find_player(r, token) if token else None
    st = {"code": r["code"], "status": r["status"], "round": r["round"], "phase": r["phase"],
          "log": r["log"][-12:], "winner": r.get("winner"), "spyCount": r.get("spyCount"),
          "host": token == r["host"],
          "deadline": int(r["deadline"] * 1000) if (r.get("phase") == "describe" and r.get("deadline")) else 0,
          "players": [], "desc": [], "serverNow": int(time.time() * 1000)}
    for i, p in enumerate(r["players"]):
        row = {"num": i, "name": p["name"], "alive": p["alive"], "here": p["token"] in members,
               "left": bool(p.get("left")),
               "submitted": (p["token"] in r.get("desc", {})) if r.get("phase") == "describe" else None,
               "voted": (p["token"] in r.get("votes", {})) if r.get("phase") == "vote" else None,
               "missed": (p["token"] in r.get("missed", [])) if r.get("phase") == "vote" else None,
               "role": p["role"] if over else None, "word": p["word"] if over else None}
        if p["token"] == token:
            row["mine"] = True
            # blind mode: nobody is told whether they are the spy -- the odd word
            # is visible but there is no way to tell which side you are on
            st["you"] = {"num": i, "name": p["name"], "alive": p["alive"], "word": p["word"],
                         "role": (p["role"] if over else None)}
        st["players"].append(row)
    if r.get("revealed") or over:
        st["desc"] = [{"name": p["name"], "text": r.get("desc", {}).get(p["token"], ""),
                       "alive": p["alive"], "mine": p["token"] == token}
                      for p in r["players"] if p["token"] in r.get("desc", {})]
    if over:
        st["myGain"] = (r.get("_gains") or {}).get(token, 0)
    return st


# ---------- draw (你画我猜) ----------
# 2026-11-05 晚整模块迁到 gq/games/draw.py：选词制 + 猜对后继续 + feed 隐藏答案。
# 这里只留 HTTP 转发，规则见模块 docstring。



class Handler(BaseHTTPRequestHandler):
    def version_string(self):
        # Server header must not announce BaseHTTP/Python -- the whole gate
        # disguise (stock 401 everywhere) depends on looking generic
        return "nginx"

    def log_message(self, fmt, *args):
        pass

    def _gate(self):
        # True = may proceed; False = a response was already written
        # (stock 401 / 303 redirect + cookie after a correct ?k=CODE)
        if gate_cookie_ok(self.headers.get("Cookie", "")):
            scan_count_ok()
            return True
        path, _, raw = self.path.partition("?")
        ip = self.client_address[0]
        k = ""
        rest = []
        for p in raw.split("&"):
            if not p:
                continue
            if p.startswith("k="):
                k = unquote(p[2:])
            else:
                rest.append(p)
        k_try = k  # keep the guess for the log even when throttling swallows it
        if k and gate_throttled(ip):
            k = ""  # too many wrong tries: treat as if no code was offered at all
        if k and hmac.compare_digest(k, ACCESS_CODE):
            gate_note_ok(ip)
            # keep k in the redirect target: the frontend captures it from the
            # address bar into localStorage (invite links then carry it) and
            # immediately scrubs the URL via history.replaceState
            k_raw = next(p[2:] for p in raw.split("&") if p.startswith("k="))
            loc = path or "/"
            params = rest + ["k=" + k_raw]
            loc += "?" + "&".join(params)
            self.send_response(303)
            self.send_header("Set-Cookie",
                             "gq_gate=" + GATE_SIG + "; Max-Age=2592000; Path=/; HttpOnly; SameSite=Lax")
            self.send_header("Location", loc)
            self.send_header("Content-Length", "0")
            self.end_headers()
            scan_note(ip, self.command, self.path, 303, k=k_try,
                      ua=self.headers.get("User-Agent", ""))
            return False
        if k:
            gate_note_fail(ip)
        # every unauthenticated request gets the same stock 401: pages and api
        # alike, no fingerprint, no hint that a passcode exists
        self._send(401, DENIED_HTML, "text/html")
        scan_note(ip, self.command, self.path, 401, k=k_try,
                  ua=self.headers.get("User-Agent", ""))
        return False

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        raw = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(raw)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _safe_path(self, url_path):
        rel = url_path.lstrip("/").split("?")[0]
        if rel == "":
            rel = "index.html"
        full = os.path.normpath(os.path.join(ROOT, rel))
        if not full.startswith(ROOT + os.sep) and full != os.path.join(ROOT, "index.html"):
            return None
        return full

    def do_HEAD(self):
        # HEAD must look like GET (same stock 401 etc.) minus the body: the
        # default 501 error page would fingerprint the server as http.server
        self._head_only = True
        self.do_GET()

    do_OPTIONS = do_HEAD  # same disguise; nobody here needs real OPTIONS

    def do_GET(self):
        path = self.path.split("?")[0]
        if not self._gate():
            return
        if path == "/api/gate/code":
            # invite-link self-heal: anyone past the gate is authorized to know
            # the code, so let the frontend refill KINV when localStorage is empty
            self._json({"code": ACCESS_CODE})
            return
        if path == "/api/state":
            qs0 = parse_qs(urlparse(self.path).query)
            hb_pid = pass_id({"pass": qs0.get("pass", [""])[0], "sig": qs0.get("sig", [""])[0]})
            with LOCK:
                data = load_state()
                if hb_pid:
                    hb.note_online(hb_pid)      # state 轮询捎带在线心跳（红包触发用）
                hb_changed = hb.hb_tick(data)
                out = {"hidden": data["hidden"], "feed": board_view(data, public_feed(data)),
                       "hb": hb.public(data)}
                if hb_changed:
                    save_state(data)
                self._json(out)
            return
        if path == "/api/hb/status":
            qs0 = parse_qs(urlparse(self.path).query)
            hb_pid = pass_id({"pass": qs0.get("pass", [""])[0], "sig": qs0.get("sig", [""])[0]})
            with LOCK:
                data = load_state()
                self._json(hb.my_status(data, hb_pid))
            return
        if path == "/api/rooms":
            # 活跃房间大厅：只列还有人的房；无人僵尸房不再显示「0/2 对局中」
            with LOCK:
                data = load_state()
                now = time.time()
                out = []
                caps = {"gomoku": 2, "duel": 2, "spy": 9, "draw": 8, "ddz": 3, "mj": 4}
                for game in ("gomoku", "spy", "draw", "duel", "ddz", "mj"):
                    rooms = game_rooms(data, game)
                    clean_game_rooms(rooms, game)
                    for code, room in rooms.items():
                        # gomoku 房没有 players 字段，座位名在 blackName/whiteName；
                        # 其余游戏用 players 列表，left+grace 到期的算已离开
                        if game == "gomoku":
                            names = [n for n in (room.get("blackName"),
                                                 room.get("whiteName")) if n]
                        else:
                            names = [p.get("name", "?") for p in (room.get("players") or [])
                                     if not is_gone(p, now)]
                        # 只有 PRESENCE 里有心跳才算「房里有人」：服务重启后内存态为空，
                        # 老 activity 不该把一个早散场的房伪装成活跃
                        pres = PRESENCE.get(code) or {}
                        seen = bool(pres.get("members") or pres.get("black") or pres.get("white"))
                        alive = seen and (now - room_last_seen(room, code)) <= ROOM_ACTIVE_WINDOW
                        status = room.get("status")
                        ended = status in ("over", "results") or room.get("phase") == "over"
                        if not alive and not ended:
                            continue          # 没人也没结束 = 僵尸对局房，不进大厅
                        if not names and not ended:
                            continue
                        out.append({"game": game, "code": code,
                                    "n": len(names) if alive else 0, "cap": caps[game],
                                    "status": status, "phase": room.get("phase"),
                                    "alive": alive, "ended": ended,
                                    "wait": max(0, caps[game] - len(names)),
                                    "names": names if alive else []})
                out.append({"game": "hb", "code": "", "n": hb.online_count(), "cap": 0,
                            "status": "official", "phase": None, "names": [],
                            "alive": True, "ended": False, "wait": 0})
                self._json({"rooms": out})
            return
        if path == "/api/board":
            with LOCK:
                data = load_state()
                self._json({"messages": board_view(data, data["messages"])})
            return
        if path == "/api/scores":
            with LOCK:
                data = load_state()
                all_best = ranked(data["scores"])
                all_avg = ranked(data.get("scores_avg", []))
            self._json({"scores": all_best[:20], "total": len(all_best),
                        "scoresAvg": all_avg[:20], "totalAvg": len(all_avg)})
            return
        if path == "/api/stickers":
            # src holds original sticker filenames (authoring metadata): never send it out
            try:
                with open(STICKERS, encoding="utf-8") as f:
                    cards = json.load(f)
            except (ValueError, OSError):
                self._json({"error": "not found"}, 404)
                return
            for c in cards:
                if isinstance(c, dict):
                    c.pop("src", None)
            self._json(cards)
            return
        if path == "/api/gomoku/state":
            qs = parse_qs(urlparse(self.path).query)
            code = qs.get("room", [""])[0]
            token = qs.get("token", [""])[0]
            with LOCK:
                data = load_state()
                room = live_gomoku_room(data, code)
                if room is None:
                    PRESENCE.pop(code, None)
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                self._json({"state": room_view(room, code, token)})
            return
        if path == "/api/duel/state":
            qs = parse_qs(urlparse(self.path).query)
            code, token = qs.get("room", [""])[0], qs.get("token", [""])[0]
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "duel", code)
                if room is None:
                    PRESENCE.pop(code, None)
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                me = find_player(room, token) if token else None
                now = time.time()
                settled = settle_shared_room(data, "duel", room, code, now)
                resumed = bool(me and resume_player(me, room, now))
                before = room["status"]
                duel_finalize(room, data)
                if room["status"] != before or resumed or settled:
                    save_state(data)
                self._json({"state": duel_view(room, code, token)})
            return
        if path == "/api/spy/state":
            qs = parse_qs(urlparse(self.path).query)
            code, token = qs.get("room", [""])[0], qs.get("token", [""])[0]
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "spy", code)
                if room is None:
                    PRESENCE.pop(code, None)
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                me = find_player(room, token) if token else None
                now = time.time()
                settled = settle_shared_room(data, "spy", room, code, now)
                if spy_tick(room, data):
                    settled = True  # 倒计时强制推进 / 人数不足散局
                if settled or (me and resume_player(me, room, now)):
                    save_state(data)
                self._json({"state": spy_view(room, code, token)})
            return
        if path == "/api/draw/state":
            qs = parse_qs(urlparse(self.path).query)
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
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                me = find_player(room, token) if token else None
                now = time.time()
                settled = settle_shared_room(data, "draw", room, code, now)
                resumed = bool(me and resume_player(me, room, now))
                before = room["phase"]
                ticked = draw_tick(room, data, now)
                if room["phase"] != before or ticked or resumed or settled:
                    save_state(data)
                self._json({"state": draw_view(room, code, token, since)})
            return
        if path == "/api/ddz/state":
            qs = parse_qs(urlparse(self.path).query)
            code, token = qs.get("room", [""])[0], qs.get("token", [""])[0]
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "ddz", code)
                if room is None:
                    PRESENCE.pop(code, None)
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                me = find_player(room, token) if token else None
                now = time.time()
                settled = settle_shared_room(data, "ddz", room, code, now)
                resumed = bool(me and resume_player(me, room, now))
                ticked = ddz_tick(room, data, now)
                if ticked or resumed or settled:
                    save_state(data)
                self._json({"state": ddz_view(room, code, token, now)})
            return
        if path == "/api/mj/state":
            qs = parse_qs(urlparse(self.path).query)
            code, token = qs.get("room", [""])[0], qs.get("token", [""])[0]
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "mj", code)
                if room is None:
                    PRESENCE.pop(code, None)
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                me = find_player(room, token) if token else None
                now = time.time()
                settled = settle_shared_room(data, "mj", room, code, now)
                resumed = bool(me and resume_player(me, room, now))
                ticked = mj_tick(room, data, now)
                if ticked or resumed or settled:
                    save_state(data)
                self._json({"state": mj_view(room, code, token, now)})
            return
        if path == "/api/leaderboard":
            qs = parse_qs(urlparse(self.path).query)
            board = qs.get("board", ["gomoku"])[0]
            mdiff = qs.get("diff", ["inter"])[0]      # 扫雷三难度独立榜
            if mdiff not in ("beg", "inter", "exp"):
                mdiff = "inter"
            with LOCK:
                data = load_state()
                rows = []
                for pid, rec in data.get("passes", {}).items():
                    st = rec.get("st", {})
                    nm = pass_display(data, pid)
                    if board == "pts":
                        # 积分总榜：签到/游戏/留言的通货，0 分的不占位
                        if rec.get("pts", 0) > 0:
                            rows.append({"name": nm, "pid": pid,
                                         "pts": rec.get("pts", 0),
                                         "cards": len(rec.get("owned", []))})
                    elif board == "gomoku" and st.get("gk_w", 0) > 0:
                        rows.append({"name": nm, "wins": st["gk_w"], "tier": gomoku_tier(st["gk_w"])})
                    elif board == "duel" and st.get("duel_best") is not None:
                        rows.append({"name": nm, "ms": st["duel_best"], "tier": duel_tier(st["duel_best"])})
                    elif board == "spy" and st.get("sp_w", 0) > 0:
                        rows.append({"name": nm, "wins": st["sp_w"], "tier": spy_tier(st["sp_w"])})
                    elif board == "draw" and st.get("dw_g", 0) > 0:
                        rows.append({"name": nm, "guesses": st["dw_g"], "tier": draw_tier(st["dw_g"])})
                    elif board == "ddz" and st.get("dz_w", 0) + st.get("dz_f", 0) > 0:
                        wins = st.get("dz_w", 0) + st.get("dz_f", 0)
                        rows.append({"name": nm, "wins": wins, "tier": ddz_tier(wins)})
                    elif board == "mj" and st.get("mj_1", 0) > 0:
                        firsts = st["mj_1"]
                        rows.append({"name": nm, "firsts": firsts, "tier": mj_tier(firsts)})
                    elif board == "rx" and st.get("rx_best") is not None:
                        rows.append({"name": nm, "ms": st["rx_best"], "tier": rx_tier(st["rx_best"])})
                    elif board in ("chimp", "num", "seq") and st.get(mem.BEST[board]) is not None:
                        best = st[mem.BEST[board]]
                        rows.append({"name": nm, "level": best, "tier": mem.tier(board, best)})
                    elif board == "mines" and st.get("mines_best_" + mdiff) is not None:
                        secs = st["mines_best_" + mdiff]
                        mn_, mw = st.get("mines_n", 0), st.get("mines_w", 0)
                        rows.append({"name": nm, "secs": secs, "diff": mdiff, "tier": mn.tier(secs, mdiff),
                                     "n": mn_, "w": mw,
                                     "rate": round(mw * 100.0 / mn_) if mn_ else None})
                    elif board == "luck":
                        n, ssr = st.get("gacha_n", 0), st.get("gacha_ssr", 0)
                        if n >= 10:
                            rows.append({"name": nm, "n": n, "ssr": ssr,
                                         "idx": round((ssr / n) / 0.05, 2)})
                if board == "pts":
                    rows.sort(key=lambda x: -x["pts"])
                elif board in ("duel", "rx"):
                    rows.sort(key=lambda x: x["ms"])
                elif board in ("chimp", "num", "seq"):
                    rows.sort(key=lambda x: -x["level"])
                elif board == "mines":
                    rows.sort(key=lambda x: x["secs"])
                elif board == "luck":
                    rows.sort(key=lambda x: -x["idx"])
                elif board == "draw":
                    rows.sort(key=lambda x: -x["guesses"])
                elif board == "mj":
                    rows.sort(key=lambda x: -x["firsts"])
                else:
                    rows.sort(key=lambda x: -x["wins"])
            self._json({"rows": rows[:10] if board == "pts" else rows[:8]})
            return
        if path == "/api/reports":
            with LOCK:
                data = load_state()
                self._json({"reports": [{"t": r.get("t", ""),
                                         "txt": report_fix_names(data, r.get("txt", "")),
                                         "pid": r.get("pid")}
                                        for r in data.get("reports", [])[-12:]]})
            return
        if path.startswith("/api/"):
            self._json({"error": "not found"}, 404)
            return
        full = self._safe_path(path)
        rel = path.lstrip("/") or "index.html"  # "/" 在 _safe_path 里映射到 index.html
        if full is None or not static_allowed(rel) or not os.path.isfile(full):
            self._json({"error": "not found"}, 404)
            return
        ext = os.path.splitext(full)[1].lower()
        with open(full, "rb") as f:
            self._send(200, f.read(), MIME.get(ext, "application/octet-stream"))

    def do_POST(self):
        path = self.path.split("?")[0]
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            self._json({"error": "bad request"}, 400)
            return
        if not gate_cookie_ok(self.headers.get("Cookie", "")):
            # same stock 401 as _gate: unauthenticated POSTs must be
            # indistinguishable from any other locked path
            self._send(401, DENIED_HTML, "text/html")
            scan_note(self.client_address[0], "POST", path, 401,
                      ua=self.headers.get("User-Agent", ""))
            return
        scan_count_ok()

        if path == "/api/hide":
            tid = str(payload.get("id", ""))
            if tid not in VALID_CARDS:
                self._json({"error": "未知卡片"}, 400)
                return
            with LOCK:
                data = load_state()
                if tid not in data["hidden"]:
                    data["hidden"].append(tid)
                    save_state(data)
                self._json({"hidden": data["hidden"]})
            return

        if path == "/api/message":
            text = str(payload.get("text", "")).strip()
            sticker = str(payload.get("sticker", "")).strip()
            if not text and not sticker:
                self._json({"error": "写点文字或选张表情再发"}, 400)
                return
            if len(text) > MAX_MESSAGE:
                self._json({"error": "留言超过 140 字"}, 400)
                return
            if sticker and sticker not in STICKER_IDS:
                self._json({"error": "没这张图"}, 400)
                return
            if text and too_soon(text):
                self._json({"error": "刚刚发过同样的内容，稍等一下"}, 429)
                return
            raw_card = payload.get("card")
            card = str(raw_card) if raw_card is not None else None
            if card not in VALID_CARDS:
                card = None
            pid = pass_id(payload)
            with LOCK:
                data = load_state()
                if sticker:
                    rec = data.get("passes", {}).get(pid) if pid else None
                    if not rec or sticker not in rec.get("owned", []):
                        self._json({"error": "这张图不在你的图鉴里，先去抽一张"}, 403)
                        return
                msg = {
                    "id": next_id("m"),
                    "text": text,
                    "card": card,
                    "pid": pid,
                    "comments": [],
                }
                if sticker:
                    msg["sticker"] = sticker
                data["messages"].append(msg)
                if len(data["messages"]) > MAX_BOARD:
                    data["messages"] = data["messages"][-MAX_BOARD:]
                save_state(data)
            # Home gets only chit-chat; claimed messages stay in the board.
            self._json({"ok": True, "feed": board_view(data, public_feed(data))})
            return

        if path == "/api/comment":
            mid = str(payload.get("id", ""))
            text = str(payload.get("text", "")).strip()
            sticker = str(payload.get("sticker", "")).strip()
            # 回复跟留言同规矩：文字或表情至少有一样，表情必须在回复者图鉴里
            if not text and not sticker:
                self._json({"error": "写点文字或选张表情再发"}, 400)
                return
            if len(text) > MAX_COMMENT:
                self._json({"error": "评论超过 140 字"}, 400)
                return
            if sticker and sticker not in STICKER_IDS:
                self._json({"error": "没这张图"}, 400)
                return
            if text and too_soon(text):
                self._json({"error": "刚刚发过同样的内容，稍等一下"}, 429)
                return
            pid = pass_id(payload)
            with LOCK:
                data = load_state()
                if sticker:
                    rec = data.get("passes", {}).get(pid) if pid else None
                    if not rec or sticker not in rec.get("owned", []):
                        self._json({"error": "这张图不在你的图鉴里，先去抽一张"}, 403)
                        return
                target = next((m for m in data["messages"] if m.get("id") == mid), None)
                if target is None:
                    self._json({"error": "这条留言不见了"}, 404)
                    return
                cmt = {"id": next_id("c"), "text": text, "pid": pid}
                if sticker:
                    cmt["sticker"] = sticker
                target["comments"].append(cmt)
                save_state(data)
                self._json({"messages": board_view(data, data["messages"])})
            return

        if path == "/api/message/edit":
            # 只能改自己的留言：pid 必须与留言作者一致（服务端校验，前端只是申请）
            mid = str(payload.get("id", ""))
            text = str(payload.get("text", "")).strip()
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "通行证无效，刷新页面重来"}, 403)
                return
            if not text or len(text) > MAX_MESSAGE:
                self._json({"error": "留言为空或超过 140 字"}, 400)
                return
            with LOCK:
                data = load_state()
                target = next((m for m in data["messages"] if m.get("id") == mid), None)
                if target is None:
                    self._json({"error": "这条留言不见了"}, 404)
                    return
                if target.get("pid") != pid:
                    self._json({"error": "只能改自己的留言"}, 403)
                    return
                target["text"] = text
                target["edited"] = 1
                save_state(data)
                self._json({"messages": board_view(data, data["messages"])})
            return

        if path == "/api/message/del":
            mid = str(payload.get("id", ""))
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "通行证无效，刷新页面重来"}, 403)
                return
            with LOCK:
                data = load_state()
                target = next((m for m in data["messages"] if m.get("id") == mid), None)
                if target is None:
                    self._json({"error": "这条留言不见了"}, 404)
                    return
                if target.get("pid") != pid:
                    self._json({"error": "只能删自己的留言"}, 403)
                    return
                data["messages"] = [m for m in data["messages"] if m.get("id") != mid]
                save_state(data)
                self._json({"messages": board_view(data, data["messages"])})
            return

        if path == "/api/message/like":
            # 一人一赞可取消：likes 存 pid 列表，再点=取消；匿名没有身份，点不了
            mid = str(payload.get("id", ""))
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "登录通行证才能点赞"}, 403)
                return
            with LOCK:
                data = load_state()
                target = next((m for m in data["messages"] if m.get("id") == mid), None)
                if target is None:
                    self._json({"error": "这条留言不见了"}, 404)
                    return
                likes = target.setdefault("likes", [])
                if pid in likes:
                    likes.remove(pid)
                else:
                    likes.append(pid)
                save_state(data)
                self._json({"ok": True, "liked": pid in likes, "likes": len(likes),
                            "messages": board_view(data, data["messages"])})
            return

        if path == "/api/comment/edit":
            cid = str(payload.get("id", ""))
            text = str(payload.get("text", "")).strip()
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "通行证无效，刷新页面重来"}, 403)
                return
            if not text or len(text) > MAX_COMMENT:
                self._json({"error": "评论为空或超过 140 字"}, 400)
                return
            with LOCK:
                data = load_state()
                hit = next(((m, c) for m in data["messages"]
                            for c in m.get("comments", []) if c.get("id") == cid), None)
                if hit is None:
                    self._json({"error": "这条评论不见了"}, 404)
                    return
                if hit[1].get("pid") != pid:
                    self._json({"error": "只能改自己的评论"}, 403)
                    return
                hit[1]["text"] = text
                hit[1]["edited"] = 1
                save_state(data)
                self._json({"messages": board_view(data, data["messages"])})
            return

        if path == "/api/comment/del":
            cid = str(payload.get("id", ""))
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "通行证无效，刷新页面重来"}, 403)
                return
            with LOCK:
                data = load_state()
                parent = next((m for m in data["messages"]
                               if any(c.get("id") == cid for c in m.get("comments", []))), None)
                if parent is None:
                    self._json({"error": "这条评论不见了"}, 404)
                    return
                target = next(c for c in parent["comments"] if c.get("id") == cid)
                if target.get("pid") != pid:
                    self._json({"error": "只能删自己的评论"}, 403)
                    return
                parent["comments"] = [c for c in parent["comments"] if c.get("id") != cid]
                save_state(data)
                self._json({"messages": board_view(data, data["messages"])})
            return

        if path == "/api/reaction/start":
            wait_ms = random.randint(1600, 4200)
            token = uuid.uuid4().hex
            now = time.time()
            with LOCK:
                # 凭证给足 10 分钟：一轮 5 测可能拖很久（走神/回消息），90s 会把
                # 还没交卷的人的凭证扫掉——交卷时"没有计时凭证"就是这么来的
                for stale in [k for k, v in TOKENS.items() if now - v["start"] > 600]:
                    del TOKENS[stale]
                TOKENS[token] = {"start": now, "wait": wait_ms}
            self._json({"token": token, "wait": wait_ms})
            return

        if path == "/api/reaction":
            token = str(payload.get("token", ""))
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            ms = payload.get("ms")
            board = str(payload.get("board", "best"))
            if board not in ("best", "avg"):
                board = "best"
            if not name:
                self._json({"error": "先给这次成绩起个名"}, 400)
                return
            if not isinstance(ms, (int, float)) or isinstance(ms, bool):
                self._json({"error": "成绩格式不对"}, 400)
                return
            ms = int(ms)
            # 双榜下限不同：单次榜 20ms（真有人单次 33ms，留着玩梗）；平均榜是
            # 5 轮取平均，<50ms 只可能是伪造，挡掉保住平均榜含金量
            floor_ms = 50 if board == "avg" else 20
            if ms < floor_ms or ms > 3000:
                self._json({"error": "这个速度不在人类范围，再来一次"}, 400)
                return
            with LOCK:
                rec = TOKENS.get(token)
            if rec is None:
                self._json({"error": "这次没有计时凭证，重新测一次"}, 400)
                return
            # 前端计时可伪造：这里只挡「直接构造请求 / 没等绿灯就提交」，不防刻意作弊
            if time.time() - rec["start"] < rec["wait"] / 1000.0 - 0.35:
                self._json({"error": "还没等绿灯呢，重新测一次"}, 400)
                return
            # 一轮成绩允许双榜各上一次（平均/单次是两个指标）；同一榜只收一次防刷屏。
            # token 不再即时消费：90s 后由 start 端的 stale 清理回收
            with LOCK:
                used = rec.setdefault("used", set())
                if board in used:
                    self._json({"error": "这个榜你已经上过了，另一个榜还能上"}, 400)
                    return
                used.add(board)
            with LOCK:
                data = load_state()
                pid = pass_id(payload)
                gain = 0
                if pid:
                    rec = pass_record(data, pid)
                    rec["name"] = name
                    st_min(rec, "rx_best", ms)  # 个人最快，成就和战绩页用
                    check_ach(data, pid, rec)   # 反应测试此前不评估成就，漏了这声
                    if rec["rx"] < RX_DAILY:
                        for ceiling, pts in RX_TIERS:
                            if ms <= ceiling:
                                gain = pts
                                break
                        if gain:
                            rec["rx"] += 1
                            rec["pts"] += gain
                target = data["scores_avg"] if board == "avg" else data["scores"]
                target.append({"name": name, "ms": ms})
                if len(target) > MAX_SCORES:
                    del target[:-MAX_SCORES]
                log_play("rx", pid, name, board, ms)
                save_state(data)
                all_best = ranked(data["scores"])
                all_avg = ranked(data["scores_avg"])
            mine = all_avg if board == "avg" else all_best
            rank = next((i + 1 for i, s in enumerate(mine) if s["name"] == name), None)
            best = next((s["ms"] for s in mine if s["name"] == name), ms)
            self._json({
                "board": board,
                "scores": all_best[:20],
                "scoresAvg": all_avg[:20],
                "total": len(all_best),
                "totalAvg": len(all_avg),
                "rank": rank,
                "best": best,
                "ptsGain": gain,
                "pts": pass_record(data, pid)["pts"] if pid else None,
            })
            return

        # ---------- P2 单人游戏：记忆三件 + 扫雷（服务端出题判卷，见 gq/games/）----------
        if path == "/api/hb/grab":
            hb.grab(self, payload)
            return
        if path == "/api/chimp/start":
            mem.start(self, "chimp", payload)
            return
        if path == "/api/chimp/clear":
            mem.clear(self, "chimp", payload)
            return
        if path == "/api/chimp/end":
            mem.end(self, "chimp", payload)
            return
        if path == "/api/num/start":
            mem.start(self, "num", payload)
            return
        if path == "/api/num/clear":
            mem.clear(self, "num", payload)
            return
        if path == "/api/num/end":
            mem.end(self, "num", payload)
            return
        if path == "/api/seq/start":
            mem.start(self, "seq", payload)
            return
        if path == "/api/seq/clear":
            mem.clear(self, "seq", payload)
            return
        if path == "/api/seq/end":
            mem.end(self, "seq", payload)
            return
        if path == "/api/mines/new":
            mn.new(self, payload)
            return
        if path == "/api/mines/click":
            mn.click(self, payload)
            return

        if path == "/api/auth/register":
            # classic simplified: ID(ascii) + password + display name; a signed local
            # pass may be linked so points/collection carry over losslessly
            uid = str(payload.get("id", "")).strip()
            pw = str(payload.get("password", ""))
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            old_pid = pass_id(payload) if payload.get("link") else None
            if not valid_uid(uid):
                self._json({"error": "ID 要 3-16 位英文、数字或下划线"}, 400)
                return
            if len(pw) < 6:
                self._json({"error": "密码至少 6 位"}, 400)
                return
            if not name:
                self._json({"error": "起个用户名"}, 400)
                return
            key = uid.lower()
            with LOCK:
                data = load_state()
                users = data.setdefault("users", {})
                if key in users:
                    self._json({"error": "这个 ID 已经被占用了"}, 400)
                    return
                new_pass = old_pid or uuid.uuid4().hex
                salt = os.urandom(16).hex()
                users[key] = {"display": uid, "name": name, "salt": salt,
                              "hash": hash_pw(pw, salt), "pass": new_pass,
                              "created": time.time()}
                rec = pass_record(data, new_pass)
                # 迎新礼包每个 IP 每天只发一次：堵「注册→退→匿名玩→再注册」的刷分循环
                # 局部变量别叫 today：会和顶部 today() 函数重名，把整个 do_POST
                # 里的 today() 都变成 UnboundLocalError（pass/boot 静默 500 的元凶）
                tday = time.strftime("%Y-%m-%d")
                welcomed = data.setdefault("welcomeIP", {})
                for k in [k for k, v in welcomed.items() if v != tday]:
                    del welcomed[k]
                ip = self.client_address[0]
                if welcomed.get(ip) == tday:
                    add_report(data, "新面孔 {} 报道进站（今天这个网络的迎新礼包已经发过了）".format(name), new_pass)
                else:
                    welcomed[ip] = tday
                    rec["pts"] += 180  # 迎新礼包：正好够一发十连
                    add_report(data, "新面孔 {} 报道进站，领了 180 迎新积分".format(name), new_pass)
                save_state(data)
            self._json({"pass": new_pass, "sig": sign(new_pass), "name": name, "id": uid})
            return

        if path == "/api/auth/login":
            uid = str(payload.get("id", "")).strip()
            pw = str(payload.get("password", ""))
            key = uid.lower()
            now = time.time()
            rec = AUTH_FAILS.get(key) or [0, 0]
            if rec[1] > now and rec[0] >= AUTH_MAX_FAILS:
                self._json({"error": "试太多次了，五分钟后再来"}, 429)
                return
            if rec[1] and rec[1] <= now:
                AUTH_FAILS.pop(key, None)
            with LOCK:
                data = load_state()
                user = data.get("users", {}).get(key)
                ok = bool(user) and hmac.compare_digest(user["hash"], hash_pw(pw, user["salt"]))
                if not ok:
                    fail = AUTH_FAILS.setdefault(key, [0, 0])
                    fail[0] += 1
                    if fail[0] >= AUTH_MAX_FAILS:
                        fail[1] = now + AUTH_LOCK
                        self._json({"error": "试太多次了，五分钟后再来"}, 429)
                        return
                    self._json({"error": "ID 或密码不对"}, 403)
                    return
                AUTH_FAILS.pop(key, None)
                pid = user.get("pass")
                if not pid:  # legacy record without a binding
                    pid = uuid.uuid4().hex
                    user["pass"] = pid
                    save_state(data)
            self._json({"pass": pid, "sig": sign(pid), "name": user["name"], "id": user["display"]})
            return

        if path == "/api/pass/boot":
            # called once per page load: issues/verifies the pass and syncs points &
            # collection; the daily visit bonus lands here too
            pid = pass_id(payload)
            if not pid:
                pid = uuid.uuid4().hex
            with LOCK:
                data = load_state()
                rec = pass_record(data, pid)
                bonus = 0
                if rec.get("lastVisit") != today():
                    rec["lastVisit"] = today()
                    rec["pts"] += VISIT_AWARD
                    bonus = VISIT_AWARD
                save_state(data)
            self._json({"pass": pid, "sig": sign(pid), "pts": rec["pts"],
                        "owned": rec["owned"], "bonus": bonus})
            return

        if path == "/api/quiz/done":
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "通行证无效，刷新页面再测一次"}, 403)
                return
            answers = payload.get("answers")
            if (not isinstance(answers, list) or len(answers) != len(QUESTIONS_DATA)
                    or not all(isinstance(a, int) and not isinstance(a, bool) and 0 <= a < 4 for a in answers)):
                self._json({"error": "答案对不上，重测一次吧"}, 400)
                return
            with LOCK:
                data = load_state()
                rec = pass_record(data, pid)
                gain = 0
                if rec.get("wk") != week_key():
                    rec["wk"] = week_key()
                    rec["pts"] += QUIZ_AWARD
                    gain = QUIZ_AWARD
                results = grade_quiz(answers)
                if not rec.get("quiz_card"):
                    rec["quiz_card"] = results["main"]
                if gain:
                    tname = next((x.get("name") for x in TYPES_DATA if x.get("id") == results["main"]), results["main"])
                    add_report(data, "{} 测出了「{}」".format(pass_display(data, pid), tname), pid)
                check_ach(data, pid, rec)
                save_state(data)
            self._json({"ok": True, "gain": gain, "pts": rec["pts"], "results": results})
            return

        if path == "/api/gacha/draw":
            # the whole economy lands here: server-side rates, pity, ownership
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "通行证无效，刷新页面重来"}, 403)
                return
            n = payload.get("n")
            n = 1 if n == 1 else (10 if n == 10 else 0)
            if not n:
                self._json({"error": "一次只能抽一张或十张"}, 400)
                return
            cost = GACHA_COST[n]
            with LOCK:
                data = load_state()
                rec = pass_record(data, pid)
                if rec["pts"] < cost:
                    self._json({"error": "积分不够，先去下棋或测反应"}, 400)
                    return
                rec["pts"] -= cost
                rarities = [pick_rarity() for _ in range(n)]
                if n == 10 and not any(r in ("SR", "SSR") for r in rarities):
                    rarities[9] = "SR"  # pity: ten-pull guarantees SR or better
                owned = set(rec.get("owned", []))
                cards = []
                for rar in rarities:
                    pool = STICKER_POOL.get(rar) or sorted(STICKER_IDS)
                    cid = random.choice(pool)
                    if cid in owned:
                        refund = DUPE_REFUND.get(rar, 2)
                        rec["pts"] += refund
                        cards.append({"id": cid, "rarity": rar, "dupe": True, "refund": refund})
                    else:
                        owned.add(cid)
                        rec["owned"] = sorted(owned)
                        cards.append({"id": cid, "rarity": rar, "dupe": False, "refund": 0})
                st_inc(rec, "gacha_n", n)
                ssr_hit = sum(1 for c in cards if c["rarity"] == "SSR")
                if ssr_hit:
                    st_inc(rec, "gacha_ssr", ssr_hit)
                    disp = pass_display(data, pid)
                    for c in cards:
                        if c["rarity"] == "SSR":
                            lb = STICKER_LABELS.get(c["id"], "No." + c["id"])
                            add_report(data, "{} 抽到了 SSR「{}」".format(disp, lb), pid)
                check_ach(data, pid, rec)
                save_state(data)
            self._json({"cards": cards, "pts": rec["pts"], "owned": rec["owned"]})
            return

        if path == "/api/gomoku/create":
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            if not name:
                self._json({"error": "先起个名字"}, 400)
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
                    self._json({"error": "房间满了，等一会儿再开"}, 400)
                    return
                code = alloc_code(data)
                if code is None:
                    self._json({"error": "房间号抽不出来了，再试一次"}, 400)
                    return
                room = new_room(name)
                room["code"] = code
                pid0 = pass_id(payload)
                room["seatPass"] = {"black": pid0, "white": None}
                if pid0:
                    pass_record(data, pid0)["name"] = name
                rooms[code] = room
                save_state(data)
            self._json({"room": code, "token": room["black"], "color": "black",
                        "state": room_view(room, code, room["black"])})
            return

        if path == "/api/gomoku/join":
            code = str(payload.get("room", "")).strip()
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            token = str(payload.get("token", ""))
            if not name:
                self._json({"error": "先起个名字"}, 400)
                return
            with LOCK:
                data = load_state()
                room = live_gomoku_room(data, code)
                if room is None:
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                # same token again = reconnect, hand back the old seat
                if token and token in (room["black"], room["white"]):
                    color = "black" if token == room["black"] else "white"
                    self._json({"room": code, "token": token, "color": color,
                                "state": room_view(room, code, token)})
                    return
                # spec:1 = spectator-only join: never claim a vacant seat
                if room["white"] is None and not payload.get("spec"):
                    room["white"] = uuid.uuid4().hex
                    room["whiteName"] = name
                    pid0 = pass_id(payload)
                    room.setdefault("seatPass", {})["white"] = pid0
                    if pid0:
                        pass_record(data, pid0)["name"] = name
                    # a finished game stays finished: flipping an "over" room back
                    # to playing would strand a full board with no rematch button
                    if room["status"] != "over":
                        room["status"] = "playing"
                    room["activity"] = time.time()
                    save_state(data)
                    self._json({"room": code, "token": room["white"], "color": "white",
                                "state": room_view(room, code, room["white"])})
                    return
                # room full: spectator tag (memory-only), still named so chat works
                spec = uuid.uuid4().hex[:12]
                pres = PRESENCE.setdefault(code, {})
                pres.setdefault("specs", {})[spec] = {"name": name, "seen": time.time(),
                                                      "pass": pass_id(payload)}
                self._json({"spectator": True, "room": code, "spec": spec,
                            "state": room_view(room, code, spec)})
            return

        if path == "/api/gomoku/move":
            code = str(payload.get("room", ""))
            token = str(payload.get("token", ""))
            r, c = payload.get("r"), payload.get("c")
            if (not isinstance(r, int) or isinstance(r, bool)
                    or not isinstance(c, int) or isinstance(c, bool)
                    or not (0 <= r < GOMOKU_N and 0 <= c < GOMOKU_N)):
                self._json({"error": "这一手不在这张棋盘上"}, 400)
                return
            with LOCK:
                data = load_state()
                room = live_gomoku_room(data, code)
                if room is None:
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                if token == room["black"]:
                    color = "black"
                elif token == room["white"]:
                    color = "white"
                else:
                    self._json({"error": "这个房间没有你的座位，看着就好"}, 403)
                    return
                if room["status"] == "waiting":
                    self._json({"error": "对手还没进来，稍等"}, 400)
                    return
                if room["status"] == "over":
                    self._json({"error": "这局已经结束了"}, 400)
                    return
                if room["turn"] != color:
                    self._json({"error": "还没轮到你"}, 400)
                    return
                if room["board"][r][c] != 0:
                    self._json({"error": "这个位置已经有子了"}, 400)
                    return
                room["board"][r][c] = 1 if color == "black" else 2
                room["last"] = [r, c]
                room["moves"] += 1
                line = win_line(room["board"], r, c)
                gain = 0
                if line:
                    room["status"] = "over"
                    room["winner"] = color
                    room["winline"] = line
                elif room["moves"] >= GOMOKU_N * GOMOKU_N:
                    room["status"] = "over"
                    room["winner"] = None
                else:
                    room["turn"] = "white" if color == "black" else "black"
                if room["status"] == "over":
                    # rated win/loss/draw, first GK_DAILY games per pass per day
                    sp = room.setdefault("seatPass", {})
                    other = "white" if color == "black" else "black"

                    def grant(pid, pts):
                        if not pid:
                            return 0
                        rec = pass_record(data, pid)
                        if rec["gk"] >= GK_DAILY:
                            return 0
                        rec["gk"] += 1
                        rec["pts"] += pts
                        return pts

                    if line:
                        gain = grant(sp.get(color), GK_AWARD["win"])
                        grant(sp.get(other), GK_AWARD["lose"])
                    else:
                        gain = grant(sp.get(color), GK_AWARD["draw"])
                        grant(sp.get(other), GK_AWARD["draw"])
                    w_pid, l_pid = sp.get(color), sp.get(other)
                    if line:
                        if w_pid:
                            st_inc(pass_record(data, w_pid), "gk_w")
                        if l_pid:
                            st_inc(pass_record(data, l_pid), "gk_l")
                        add_report(data, "{} 五子棋战胜了 {}".format(
                            pass_display(data, w_pid), pass_display(data, l_pid)), w_pid)
                    else:
                        for pid2 in (w_pid, l_pid):
                            if pid2:
                                st_inc(pass_record(data, pid2), "gk_d")
                    for pid2 in (sp.get("black"), sp.get("white")):
                        if pid2:
                            check_ach(data, pid2, pass_record(data, pid2))
                    if line:
                        log_play("gomoku", w_pid, pass_display(data, w_pid), "win", GK_AWARD["win"])
                        log_play("gomoku", l_pid, pass_display(data, l_pid), "lose", GK_AWARD["lose"])
                    else:
                        log_play("gomoku", w_pid, pass_display(data, w_pid), "draw", GK_AWARD["draw"])
                        log_play("gomoku", l_pid, pass_display(data, l_pid), "draw", GK_AWARD["draw"])
                room["activity"] = time.time()
                save_state(data)
                self._json({"state": room_view(room, code, token), "ptsGain": gain})
            return

        if path == "/api/gomoku/rematch":
            code = str(payload.get("room", ""))
            token = str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_gomoku_room(data, code)
                if room is None:
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                if token not in (room["black"], room["white"]):
                    self._json({"error": "观战的话，看就好了"}, 403)
                    return
                if room["status"] != "over":
                    self._json({"error": "这局还没结束，下着呢"}, 400)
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
                room["status"] = "playing" if room["white"] else "waiting"
                room["activity"] = time.time()
                save_state(data)
                color = "black" if token == room["black"] else "white"
                self._json({"state": room_view(room, code, token), "color": color})
            return

        if path == "/api/gomoku/leave":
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
                    if color and mode == "active":
                        pres["leftB" if color == "black" else "leftW"] = now
                    elif color:
                        pres[color] = now
                        room["activity"] = now
                        save_state(data)
            self._json({"ok": True})
            return

        if path == "/api/gomoku/chat":
            # banter channel for players and spectators alike; name stamped server-side,
            # stickers only from the sender's own collection
            code = str(payload.get("room", ""))
            token = str(payload.get("token", ""))
            text = str(payload.get("text", "")).strip()[:CHAT_MAXLEN]
            sticker = str(payload.get("sticker", "")).strip()
            if not text and not sticker:
                self._json({"error": "说点啥吧"}, 400)
                return
            if sticker and sticker not in STICKER_IDS:
                self._json({"error": "没这张图"}, 400)
                return
            with LOCK:
                data = load_state()
                room = live_gomoku_room(data, code)
                if room is None:
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                pres = PRESENCE.setdefault(code, {})
                specs = pres.setdefault("specs", {})
                now = time.time()
                pid = None
                if token == room["black"]:
                    name, seat_key, spec_tok = room["blackName"], "chatB", None
                    pid = (room.get("seatPass") or {}).get("black")
                elif token == room["white"]:
                    name, seat_key, spec_tok = room["whiteName"], "chatW", None
                    pid = (room.get("seatPass") or {}).get("white")
                elif token in specs:
                    name, seat_key, spec_tok = specs[token]["name"], None, token
                    pid = specs[token].get("pass")
                else:
                    self._json({"error": "先进房再说话"}, 403)
                    return
                if sticker:
                    rec = data.get("passes", {}).get(pid) if pid else None
                    if not rec or sticker not in rec.get("owned", []):
                        self._json({"error": "这张图不在你的图鉴里，先去抽一张"}, 403)
                        return
                if seat_key:
                    if now - pres.get(seat_key, 0) < CHAT_COOLDOWN:
                        self._json({"error": "弹幕发太快了，缓缓"}, 429)
                        return
                    pres[seat_key] = now
                else:
                    if now - specs[spec_tok].get("chatAt", 0) < CHAT_COOLDOWN:
                        self._json({"error": "弹幕发太快了，缓缓"}, 429)
                        return
                    specs[spec_tok]["chatAt"] = now
                    specs[spec_tok]["seen"] = now
                chat = pres.setdefault("chat", [])
                msg = {"n": name, "t": text}
                if sticker:
                    msg["st"] = sticker
                chat.append(msg)
                del chat[:-CHAT_MAX]
                self._json({"ok": True, "chat": chat})
            return

        if path == "/api/gomoku/takeover":
            # a spectator claims a runaway/stepped-down seat; the board stays as-is
            code = str(payload.get("room", ""))
            token = str(payload.get("token", ""))
            want = str(payload.get("seat", ""))
            with LOCK:
                data = load_state()
                room = live_gomoku_room(data, code)
                if room is None:
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                pres = PRESENCE.setdefault(code, {})
                specs = pres.setdefault("specs", {})
                if token not in specs:
                    self._json({"error": "先以观战进房，才能接盘"}, 403)
                    return
                now = time.time()
                options = [c for c in ("black", "white") if seat_takeable(room, pres, c, now)]
                if want in options:
                    seat = want
                elif len(options) == 1:
                    seat = options[0]
                else:
                    self._json({"error": "现在没有能接的座位"}, 400)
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
                pres[seat] = now
                pres["leftB" if seat == "black" else "leftW"] = 0
                if room["status"] != "over":
                    room["status"] = "playing" if (room["black"] and room["white"]) else "waiting"
                room["activity"] = time.time()
                save_state(data)
                color = "black" if token == room["black"] else "white"
                self._json({"state": room_view(room, code, token), "color": color, "token": token})
            return

        if path == "/api/gomoku/stepdown":
            # give up the seat, keep watching; board stays for whoever takes over
            code = str(payload.get("room", ""))
            token = str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_gomoku_room(data, code)
                if room is None:
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                pres = PRESENCE.setdefault(code, {})
                specs = pres.setdefault("specs", {})
                if token == room["black"]:
                    seat, name = "black", room["blackName"]
                elif token == room["white"]:
                    seat, name = "white", room["whiteName"]
                else:
                    self._json({"error": "你本来就没在座位上"}, 400)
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
                self._json({"state": room_view(room, code, token)})
            return

        if path == "/api/pass/profile":
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "通行证无效，刷新页面重来"}, 403)
                return
            with LOCK:
                data = load_state()
                rec = pass_record(data, pid)
                st = rec.get("st", {})
                n, ssr = st.get("gacha_n", 0), st.get("gacha_ssr", 0)
                luck_idx = round((ssr / n) / 0.05, 2) if n >= 10 else None
                quiz_name = None
                if rec.get("quiz_card"):
                    t = next((x for x in TYPES_DATA if x.get("id") == rec["quiz_card"]), None)
                    quiz_name = t.get("name") if t else rec["quiz_card"]
                have = set(rec.get("ach", []))
                achs = [{"id": k, "name": nm, "desc": ds, "unlocked": k in have} for k, nm, ds in ACH_DEFS]
            self._json({
                "name": pass_display(data, pid), "pts": rec.get("pts", 0),
                "owned": len(rec.get("owned", [])), "total": len(STICKER_IDS),
                "st": st,
                "tiers": tiers_view(st),
                "luck": {"n": n, "ssr": ssr, "index": luck_idx},
                "ach": achs, "quizCard": quiz_name,
            })
            return

        if path == "/api/pass/pub":
            # 他人公开档案：战报/留言板点名字看一眼。只出展示字段，不含任何凭证
            qpid = str(payload.get("pid", ""))
            with LOCK:
                data = load_state()
                rec = data.get("passes", {}).get(qpid)
                if rec is None:
                    self._json({"error": "找不到这位群友"}, 404)
                    return
                st = rec.get("st", {})
                n, ssr = st.get("gacha_n", 0), st.get("gacha_ssr", 0)
                quiz_name = None
                if rec.get("quiz_card"):
                    t = next((x for x in TYPES_DATA if x.get("id") == rec["quiz_card"]), None)
                    quiz_name = t.get("name") if t else rec["quiz_card"]
                have = set(rec.get("ach", []))
                # 公开档案只出已解锁的成就：未解锁的名字不剧透，也省字节
                achs = [{"id": k, "name": nm, "desc": ds, "unlocked": True}
                        for k, nm, ds in ACH_DEFS if k in have]
                self._json({
                    "name": pass_display(data, qpid), "pts": rec.get("pts", 0),
                    "owned": len(rec.get("owned", [])), "total": len(STICKER_IDS),
                    "quizCard": quiz_name,
                    "tiers": tiers_view(st),
                    "rx_best": st.get("rx_best"),
                    "st": st,
                    "ach": achs,
                })
            return

        # ---------- duel (手速对决) ----------
        if path == "/api/duel/create":
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            if not name:
                self._json({"error": "先起个名字"}, 400)
                return
            with LOCK:
                data = load_state()
                rooms = game_rooms(data, "duel")
                clean_game_rooms(rooms, "duel")
                code = alloc_code(data)
                if not code:
                    self._json({"error": "房间号抽不出来了，再试一次"}, 400)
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
            self._json({"room": code, "token": token, "state": duel_view(rooms[code], code, token)})
            return
        if path == "/api/duel/join":
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            code = str(payload.get("room", "")).strip()
            tok = str(payload.get("token", ""))
            if not name:
                self._json({"error": "先起个名字"}, 400)
                return
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "duel", code)
                if room is None:
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                me = find_player(room, tok) if tok else None
                if me:
                    now = time.time()
                    if not is_gone(me, now):
                        if resume_player(me, room, now):
                            room["activity"] = now
                            save_state(data)
                        self._json({"room": code, "token": tok, "state": duel_view(room, code, tok)})
                        return
                    if room["status"] == "lobby":
                        room["players"] = [p for p in room["players"] if p is not me]
                        save_state(data)
                    else:
                        self._json({"spectator": True, "room": code, "state": duel_view(room, code, None)})
                        return
                if room["status"] != "lobby":
                    self._json({"spectator": True, "room": code, "state": duel_view(room, code, None)})
                    return
                if len(room["players"]) >= 8:
                    self._json({"spectator": True, "room": code, "state": duel_view(room, code, None)})
                    return
                token = uuid.uuid4().hex
                pid0 = pass_id(payload)
                if pid0:
                    pass_record(data, pid0)["name"] = name
                room["players"].append({"token": token, "name": name, "pass": pid0})
                room["activity"] = time.time()
                save_state(data)
                self._json({"room": code, "token": token, "state": duel_view(room, code, token)})
            return
        if path == "/api/duel/arm":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "duel", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                if is_gone(me):
                    self._json({"error": "你已经离开这局了"}, 403)
                    return
                if room["status"] == "armed":
                    self._json({"error": "这轮已经在跑了"}, 400)
                    return
                # a new round is the safe point to drop players who left
                room["players"] = [p for p in room["players"] if not is_gone(p)]
                if not room["players"]:
                    self._json({"error": "房间里没人了"}, 400)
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
                self._json({"state": duel_view(room, code, token)})
            return
        if path == "/api/duel/click":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            rnd = payload.get("round")
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "duel", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                if is_gone(me):
                    self._json({"error": "你已经离开这局了"}, 403)
                    return
                if room["status"] != "armed" or rnd != room["round"]:
                    self._json({"error": "这一轮已经结束了"}, 400)
                    return
                if token not in room["clicks"]:
                    room["clicks"][token] = {"t": time.time()}
                before = room["status"]
                duel_finalize(room, data)
                room["activity"] = time.time()
                save_state(data)
                self._json({"state": duel_view(room, code, token)})
            return

        # ---------- spy (谁是卧底) ----------
        if path == "/api/spy/create":
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            if not name:
                self._json({"error": "先起个名字"}, 400)
                return
            with LOCK:
                data = load_state()
                rooms = game_rooms(data, "spy")
                clean_game_rooms(rooms, "spy")
                code = alloc_code(data)
                if not code:
                    self._json({"error": "房间号抽不出来了，再试一次"}, 400)
                    return
                token = uuid.uuid4().hex
                pid0 = pass_id(payload)
                if pid0:
                    pass_record(data, pid0)["name"] = name
                rooms[code] = {"code": code, "created": time.time(), "activity": time.time(),
                               "host": token, "round": 0, "status": "lobby", "phase": None,
                               "players": [{"token": token, "name": name, "pass": pass_id(payload),
                                            "alive": True, "role": None, "word": None}],
                               "desc": {}, "revealed": False, "votes": {},
                               "log": [], "winner": None, "spyCount": 0}
                save_state(data)
            self._json({"room": code, "token": token, "state": spy_view(rooms[code], code, token)})
            return
        if path == "/api/spy/join":
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            code = str(payload.get("room", "")).strip()
            tok = str(payload.get("token", ""))
            if not name:
                self._json({"error": "先起个名字"}, 400)
                return
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "spy", code)
                if room is None:
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                me = find_player(room, tok) if tok else None
                if me:
                    now = time.time()
                    if not is_gone(me, now):
                        if resume_player(me, room, now):
                            room["activity"] = now
                            save_state(data)
                        self._json({"room": code, "token": tok, "state": spy_view(room, code, tok)})
                        return
                    if room["status"] == "lobby":
                        room["players"] = [p for p in room["players"] if p is not me]
                        save_state(data)
                    else:
                        self._json({"spectator": True, "room": code, "state": spy_view(room, code, None)})
                        return
                if room["status"] != "lobby" or len(room["players"]) >= 8:
                    self._json({"spectator": True, "room": code, "state": spy_view(room, code, None)})
                    return
                token = uuid.uuid4().hex
                pid0 = pass_id(payload)
                if pid0:
                    pass_record(data, pid0)["name"] = name
                room["players"].append({"token": token, "name": name, "pass": pid0,
                                        "alive": True, "role": None, "word": None})
                room["activity"] = time.time()
                save_state(data)
                self._json({"room": code, "token": token, "state": spy_view(room, code, token)})
            return
        if path in ("/api/spy/start", "/api/spy/again"):
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "spy", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                if is_gone(me):
                    self._json({"error": "你已经离开这局了"}, 403)
                    return
                if token != room["host"]:
                    self._json({"error": "等房主发牌"}, 403)
                    return
                # a fresh deal drops players who left the previous match
                room["players"] = [p for p in room["players"] if not is_gone(p)]
                if not room["players"]:
                    self._json({"error": "房间里没人了"}, 400)
                    return
                if room["host"] not in [p["token"] for p in room["players"]]:
                    room["host"] = room["players"][0]["token"]
                # start = deal from the lobby; again = re-deal only after a finished
                # game -- without this guard a stale tab re-deals mid-game
                if path == "/api/spy/start" and room["status"] != "lobby":
                    self._json({"error": "这局已经开了"}, 400)
                    return
                if path == "/api/spy/again" and room["status"] != "over":
                    self._json({"error": "这局还没结束"}, 400)
                    return
                n = len(room["players"])
                if n < 3:
                    self._json({"error": "人不够，至少 3 人"}, 400)
                    return
                pairs = [w for w in load_words("spy") if isinstance(w, list) and len(w) == 2 and all(isinstance(x, str) and x.strip() for x in w)]
                if not pairs:
                    self._json({"error": "词库空了，往 data/spy_words.json 加几对词"}, 400)
                    return
                pair = random.choice(pairs)
                spy_n = 1 if n < 6 else 2
                spy_idx = random.sample(range(n), spy_n)
                for i, p in enumerate(room["players"]):
                    p["role"] = "spy" if i in spy_idx else "civilian"
                    p["word"] = pair[1] if i in spy_idx else pair[0]
                    p["alive"] = True
                room["spyCount"] = spy_n
                room["status"] = "playing"
                room["round"] = 1
                room["phase"] = "describe"
                room["desc"] = {}
                room["allDesc"] = []
                room["missed"] = []
                room["deadline"] = time.time() + SPY_DESC_SECS
                room["revealed"] = False
                room["votes"] = {}
                room["winner"] = None
                room["log"] = ["第 1 轮描述开始，每人一句（{} 个卧底在这局里）".format(spy_n)]
                room["activity"] = time.time()
                save_state(data)
                self._json({"state": spy_view(room, code, token)})
            return
        if path == "/api/spy/describe":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "spy", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在局里"}, 404)
                    return
                if is_gone(me):
                    self._json({"error": "你已经离开这局了"}, 403)
                    return
                if room["status"] != "playing" or room["phase"] != "describe":
                    self._json({"error": "现在不是描述环节"}, 400)
                    return
                if not me["alive"]:
                    self._json({"error": "你出局了，看戏就好"}, 403)
                    return
                text = str(payload.get("text", "")).strip()[:40]
                if not text:
                    self._json({"error": "描述不能为空"}, 400)
                    return
                # 每一轮必须新说辞：不许复述本轮已交的、也不许复述之前任何一轮的
                norm = "".join(text.split()).lower()
                for old in room.setdefault("allDesc", []):
                    if norm == old or (len(norm) >= 4 and (norm in old or old in norm)):
                        self._json({"error": "这说辞有人说过（换皮也算），来点新的"}, 400)
                        return
                room["allDesc"].append(norm)
                room["desc"][token] = text
                spy_advance(room, data)
                room["activity"] = time.time()
                save_state(data)
                self._json({"state": spy_view(room, code, token)})
            return
        if path == "/api/spy/vote":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "spy", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在局里"}, 404)
                    return
                if is_gone(me):
                    self._json({"error": "你已经离开这局了"}, 403)
                    return
                if room["status"] != "playing" or room["phase"] != "vote":
                    self._json({"error": "现在不是投票环节"}, 400)
                    return
                if not me["alive"]:
                    self._json({"error": "你出局了，看戏就好"}, 403)
                    return
                target = payload.get("target")
                alive = spy_alive(room)
                alive_nums = [i for i, p in enumerate(room["players"]) if p["alive"]]
                me_num = room["players"].index(me)
                if target == me_num:
                    self._json({"error": "不能投自己"}, 400)
                    return
                if target != "abstain" and (not isinstance(target, int) or isinstance(target, bool) or target not in alive_nums):
                    self._json({"error": "投给在场的人"}, 400)
                    return
                target_tok = "abstain" if target == "abstain" else room["players"][target]["token"]
                room["votes"][token] = target_tok
                spy_advance(room, data)
                room["activity"] = time.time()
                save_state(data)
                self._json({"state": spy_view(room, code, token)})
            return
        if path == "/api/spy/skip":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            target = payload.get("target")
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "spy", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在局里"}, 404)
                    return
                if is_gone(me):
                    self._json({"error": "你已经离开这局了"}, 403)
                    return
                if token != room["host"]:
                    self._json({"error": "只有房主能跳过"}, 403)
                    return
                if (not isinstance(target, int) or isinstance(target, bool)
                        or target < 0 or target >= len(room["players"])
                        or not room["players"][target]["alive"]):
                    self._json({"error": "跳过在场的人"}, 400)
                    return
                tp_tok = room["players"][target]["token"]
                if room["phase"] == "describe":
                    room["desc"][tp_tok] = room["desc"].get(tp_tok, "")
                elif room["phase"] == "vote":
                    room["votes"][tp_tok] = "abstain"
                spy_advance(room, data)
                room["activity"] = time.time()
                save_state(data)
                self._json({"state": spy_view(room, code, token)})
            return

        # ---------- draw (你画我猜) ----------
        if path == "/api/draw/create":
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            if not name:
                self._json({"error": "先起个名字"}, 400)
                return
            with LOCK:
                data = load_state()
                rooms = game_rooms(data, "draw")
                clean_game_rooms(rooms, "draw")
                code = alloc_code(data)
                if not code:
                    self._json({"error": "房间号抽不出来了，再试一次"}, 400)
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
            self._json({"room": code, "token": token, "state": draw_view(rooms[code], code, token, 0)})
            return
        if path == "/api/draw/join":
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            code = str(payload.get("room", "")).strip()
            tok = str(payload.get("token", ""))
            if not name:
                self._json({"error": "先起个名字"}, 400)
                return
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "draw", code)
                if room is None:
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                me = find_player(room, tok) if tok else None
                if me:
                    now = time.time()
                    if not is_gone(me, now):
                        if resume_player(me, room, now):
                            room["activity"] = now
                            save_state(data)
                        self._json({"room": code, "token": tok, "state": draw_view(room, code, tok, 0)})
                        return
                    if room["status"] == "lobby":
                        room["players"] = [p for p in room["players"] if p is not me]
                        save_state(data)
                    else:
                        self._json({"spectator": True, "room": code, "state": draw_view(room, code, None, 0)})
                        return
                if room["status"] != "lobby" or len(room["players"]) >= 8:
                    self._json({"spectator": True, "room": code, "state": draw_view(room, code, None, 0)})
                    return
                token = uuid.uuid4().hex
                pid0 = pass_id(payload)
                if pid0:
                    pass_record(data, pid0)["name"] = name
                room["players"].append({"token": token, "name": name, "pass": pid0, "score": 0})
                room["activity"] = time.time()
                save_state(data)
                self._json({"room": code, "token": token, "state": draw_view(room, code, token, 0)})
            return
        if path in ("/api/draw/start", "/api/draw/next"):
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "draw", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                if path == "/api/draw/start":
                    if room["status"] != "lobby" and room.get("phase") != "over":
                        self._json({"error": "对局已经开始了"}, 400)
                        return
                    if token != room["host"]:
                        self._json({"error": "等房主开局"}, 403)
                        return
                    alive = [p for p in room["players"] if not p.get("left")]
                    if len(alive) < 2:
                        self._json({"error": "人不够，至少 2 人"}, 400)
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
                    self._json({"error": "这轮还没结束"}, 400)
                    return
                if room.get("totalRounds") and room["round"] >= room["totalRounds"]:
                    draw_advance(room, data)        # 打满轮数 → 收官而不是再开一轮
                    room["activity"] = time.time()
                    save_state(data)
                    self._json({"state": draw_view(room, code, token, 0)})
                    return
                idx = draw_next_painter(room)
                if idx is None:
                    draw_advance(room, data)
                    room["activity"] = time.time()
                    save_state(data)
                    self._json({"state": draw_view(room, code, token, 0)})
                    return
                room["round"] += 1
                room["painterIdx"] = idx
                draw_begin_picking(room)
                room["activity"] = time.time()
                save_state(data)
                self._json({"state": draw_view(room, code, token, 0)})
            return
        if path == "/api/draw/word":
            # 画师定词：词库三选一，或自定义 ≤16 字
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "draw", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                painter = room["players"][room["painterIdx"] % len(room["players"])] if room["players"] else None
                if room["status"] != "playing" or room["phase"] != "picking" or not painter or painter["token"] != token:
                    self._json({"error": "现在不是你选词"}, 403)
                    return
                err = draw_pick_word(room, payload.get("word"))
                if err:
                    self._json({"error": err}, 400)
                    return
                room["activity"] = time.time()
                save_state(data)
                self._json({"state": draw_view(room, code, token, 0)})
            return
        if path == "/api/draw/stroke":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "draw", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                painter = room["players"][room["painterIdx"] % len(room["players"])] if room["players"] else None
                if room["status"] != "playing" or room["phase"] != "draw" or not painter or painter["token"] != token:
                    self._json({"error": "现在不是你画"}, 403)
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
                        self._json({"error": "笔画数据不对"}, 400)
                        return
                    if seq == len(room["strokes"]) + 1:
                        if len(room["strokes"]) >= 400:
                            self._json({"error": "画不下了，清一下再画"}, 400)
                            return
                        room["strokes"].append({"seq": seq, "points": points, "c": color, "w": w})
                    elif 1 <= seq <= len(room["strokes"]):
                        room["strokes"][seq - 1] = {"seq": seq, "points": points, "c": color, "w": w}
                room["activity"] = time.time()
                save_state(data)
                # len is the authoritative stroke count: the client reconciles its
                # seq counter against it, so undo/tap/reorder can never desync it
                self._json({"ok": True, "len": len(room["strokes"])})
            return
        if path == "/api/draw/guess":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "draw", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                painter = room["players"][room["painterIdx"] % len(room["players"])] if room["players"] else None
                if room["status"] != "playing" or room["phase"] != "draw":
                    self._json({"error": "这一轮已经结束了"}, 400)
                    return
                if painter and painter["token"] == token:
                    self._json({"error": "画画的人不能猜"}, 403)
                    return
                if any(h["token"] == token for h in room.get("hits", [])):
                    self._json({"error": "你已经猜对了，等下一轮"}, 400)
                    return
                text = str(payload.get("text", "")).strip()[:30]
                if not text:
                    self._json({"error": "先写个答案"}, 400)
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
                self._json({"ok": True})
            return

        # ---------- ddz 斗地主（3 人，硬防伪；逻辑全在 gq/games/ddz.py） ----------
        if path == "/api/ddz/create":
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            if not name:
                self._json({"error": "先起个名字"}, 400)
                return
            with LOCK:
                data = load_state()
                rooms = game_rooms(data, "ddz")
                clean_game_rooms(rooms, "ddz")
                code = alloc_code(data)
                if not code:
                    self._json({"error": "房间号抽不出来了，再试一次"}, 400)
                    return
                token = uuid.uuid4().hex
                pid0 = pass_id(payload)
                if pid0:
                    pass_record(data, pid0)["name"] = name
                rooms[code] = ddz_room(code, token, name, pid0)
                save_state(data)
                self._json({"room": code, "token": token,
                            "state": ddz_view(rooms[code], code, token)})
            return
        if path == "/api/ddz/join":
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            code = str(payload.get("room", "")).strip()
            tok = str(payload.get("token", ""))
            if not name:
                self._json({"error": "先起个名字"}, 400)
                return
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "ddz", code)
                if room is None:
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                me = find_player(room, tok) if tok else None
                if me:
                    now = time.time()
                    if not is_gone(me, now):
                        if resume_player(me, room, now):
                            room["activity"] = now
                            save_state(data)
                        self._json({"room": code, "token": tok, "state": ddz_view(room, code, tok, now)})
                        return
                    if room["status"] == "lobby":
                        room["players"] = [p for p in room["players"] if p is not me]
                        save_state(data)
                    else:
                        self._json({"spectator": True, "room": code, "state": ddz_view(room, code, None, now)})
                        return
                # 斗地主只有 3 个座位：满了或在局中进来 = 观战
                if room["status"] != "lobby" or len(room["players"]) >= 3:
                    self._json({"spectator": True, "room": code, "state": ddz_view(room, code, None)})
                    return
                token = uuid.uuid4().hex
                pid0 = pass_id(payload)
                if pid0:
                    pass_record(data, pid0)["name"] = name
                room["players"].append({"token": token, "name": name, "pass": pid0, "score": 0})
                room["activity"] = time.time()
                save_state(data)
                self._json({"room": code, "token": token, "state": ddz_view(room, code, token)})
            return
        if path == "/api/ddz/start":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "ddz", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                if room["status"] != "lobby" and room.get("phase") != "over":
                    self._json({"error": "对局已经开始了"}, 400)
                    return
                if token != room["host"]:
                    self._json({"error": "等房主开局"}, 403)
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
                if len(alive) < 3:
                    self._json({"error": "斗地主要 3 个人，还差 {}".format(3 - len(alive))}, 400)
                    return
                room["players"] = alive
                ddz_start(room, now)
                room["activity"] = now
                save_state(data)
                self._json({"state": ddz_view(room, code, token, now)})
            return
        if path == "/api/ddz/bid":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "ddz", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                now = time.time()
                err = ddz_on_bid(room, data, me, payload.get("score", 0), now)
                if err:
                    self._json({"error": err}, 400)
                    return
                room["activity"] = now
                save_state(data)
                self._json({"state": ddz_view(room, code, token, now)})
            return
        if path == "/api/ddz/play":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            cards = payload.get("cards")
            if not isinstance(cards, list):
                self._json({"error": "cards 得是牌号数组"}, 400)
                return
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "ddz", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                now = time.time()
                err = ddz_on_play(room, data, me, cards, now)
                if err:
                    self._json({"error": err}, 400)
                    return
                room["activity"] = now
                save_state(data)
                self._json({"state": ddz_view(room, code, token, now)})
            return

        # ---------- mj 雀魂麻将（4 人半庄，硬防伪；逻辑全在 gq/games/mj.py） ----------
        if path == "/api/mj/create":
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            if not name:
                self._json({"error": "先起个名字"}, 400)
                return
            with LOCK:
                data = load_state()
                rooms = game_rooms(data, "mj")
                clean_game_rooms(rooms, "mj")
                code = alloc_code(data)
                if not code:
                    self._json({"error": "房间号抽不出来了，再试一次"}, 400)
                    return
                token = uuid.uuid4().hex
                pid0 = pass_id(payload)
                if pid0:
                    pass_record(data, pid0)["name"] = name
                rooms[code] = mj_room(code, token, name, pid0)
                save_state(data)
                self._json({"room": code, "token": token,
                            "state": mj_view(rooms[code], code, token)})
            return
        if path == "/api/mj/join":
            name = str(payload.get("name", "")).strip()[:MAX_NAME]
            code = str(payload.get("room", "")).strip()
            tok = str(payload.get("token", ""))
            if not name:
                self._json({"error": "先起个名字"}, 400)
                return
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "mj", code)
                if room is None:
                    self._json({"error": "房间不存在，或已经过期"}, 404)
                    return
                me = find_player(room, tok) if tok else None
                if me:
                    now = time.time()
                    if not is_gone(me, now):
                        if resume_player(me, room, now):
                            room["activity"] = now
                            save_state(data)
                        self._json({"room": code, "token": tok, "state": mj_view(room, code, tok, now)})
                        return
                    if room["status"] == "lobby":
                        room["players"] = [p for p in room["players"] if p is not me]
                        save_state(data)
                    else:
                        self._json({"spectator": True, "room": code, "state": mj_view(room, code, None, now)})
                        return
                # 麻将只有 4 个座位：满了或在局中进来 = 观战
                if room["status"] != "lobby" or len(room["players"]) >= 4:
                    self._json({"spectator": True, "room": code, "state": mj_view(room, code, None)})
                    return
                token = uuid.uuid4().hex
                pid0 = pass_id(payload)
                if pid0:
                    pass_record(data, pid0)["name"] = name
                room["players"].append({"token": token, "name": name, "pass": pid0, "score": 0})
                room["activity"] = time.time()
                save_state(data)
                self._json({"room": code, "token": token, "state": mj_view(room, code, token)})
            return
        if path == "/api/mj/start":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "mj", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                if room["status"] != "lobby" and room.get("phase") != "over":
                    self._json({"error": "对局已经开始了"}, 400)
                    return
                if token != room["host"]:
                    self._json({"error": "等房主开局"}, 403)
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
                if len(alive) < 4:
                    self._json({"error": "麻将要 4 个人，还差 {}".format(4 - len(alive))}, 400)
                    return
                room["players"] = alive
                mj_start_game(room, now)
                room["activity"] = now
                save_state(data)
                self._json({"state": mj_view(room, code, token, now)})
            return
        if path == "/api/mj/act":
            code, token = str(payload.get("room", "")), str(payload.get("token", ""))
            act = payload.get("act") if isinstance(payload.get("act"), dict) else payload
            tiles = act.get("tiles")
            if tiles is not None and (not isinstance(tiles, list)
                                      or any(not isinstance(t, int) for t in tiles)):
                self._json({"error": "tiles 得是牌号数组"}, 400)
                return
            with LOCK:
                data = load_state()
                room = live_shared_room(data, "mj", code)
                me = find_player(room, token) if room else None
                if room is None or me is None:
                    self._json({"error": "房间不存在，或你不在座位上"}, 404)
                    return
                now = time.time()
                try:
                    err = mj_act(room, data, me, act, now)
                except (TypeError, ValueError):
                    err = "行动参数不对"
                if err:
                    self._json({"error": err}, 400)
                    return
                room["activity"] = now
                save_state(data)
                self._json({"state": mj_view(room, code, token, now)})
            return

        # ---------- shared: leave a spy/draw/duel/ddz/mj room ----------
        if path == "/api/room/leave":
            # "active" (exit button / go spectate) is final and instant; "passive"
            # (pagehide beacon, network loss) buys PASSIVE_GRACE so a returning tab
            # gets its seat and host back. default active keeps old buttons as-is.
            # lobby/finished rows drop outright; a live spy/draw row stays (vote/
            # painter indices must not shift) and is marked left; duel live rows
            # drop too, since results are token/name based.
            game = str(payload.get("game", ""))
            code = str(payload.get("room", ""))
            token = str(payload.get("token", ""))
            mode = str(payload.get("mode", "active")).strip().lower()
            if mode not in ("active", "passive"):
                mode = "active"
            result = {"ok": True, "removed": False, "left": False}
            if game in ("spy", "draw", "duel", "ddz", "mj"):
                with LOCK:
                    data = load_state()
                    room = game_rooms(data, game).get(code)
                    me = find_player(room, token) if room else None
                    if room is not None and me is not None:
                        now = time.time()
                        finished = room["status"] in ("lobby", "over", "results")
                        hard = finished or (game == "duel" and room["status"] in ("armed", "playing"))
                        if hard and mode == "active":
                            room["players"] = [p for p in room["players"] if p["token"] != token]
                            result["removed"] = True
                        else:
                            me["left"] = True
                            me["left_at"] = now
                            result["left"] = True
                            if mode == "passive":
                                me["grace_until"] = now + PASSIVE_GRACE
                                me["was_host"] = room["host"] == token
                            else:
                                me.pop("grace_until", None)
                                me.pop("was_host", None)
                        # host handover is part of the "final" side only; a passive
                        # leave keeps the host seat reserved until the grace runs out
                        if room["host"] == token and mode == "active":
                            nxt = last_active_token(room, code)
                            if nxt:
                                room["host"] = nxt
                        if result["removed"] and not room["players"]:
                            del game_rooms(data, game)[code]
                            PRESENCE.pop(code, None)
                        else:
                            room["activity"] = now
                        save_state(data)
            self._json(result)
            return

        self._json({"error": "not found"}, 404)


if __name__ == "__main__":
    print("group-quiz running at http://%s:%d" % (HOST, PORT))
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
