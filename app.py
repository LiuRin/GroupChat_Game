"""GroupChat_Game 服务端入口（零第三方依赖）：HTTP 路由 + state.json 读写 + 进站口令 + 静态白名单。

运行：`python app.py`（默认 127.0.0.1:8787）；`HOST` / `PORT` / `GQ_STATE` 环境变量可覆盖。
分层约定：
  - 系统层在 gq/（auth/store/points/rooms/registry/gacha/playlog），游戏逻辑在 gq/games/*.py，
    模块底部 register() 自注册；app.py 只做「查表分发」，不为单个游戏加 if 分支。
  - 所有 state 读改写都在 `with LOCK` 内完成；写盘走 gq.store.save_state
    （线程唯一 tmp 名 + os.replace，别在这里直接 open("state.json","w")）。
红线（docs/RULES.md）：
  - 静态服务是白名单：state.json / app.py / data/ 词库永远不能从这里下发。
  - 请求里来的身份（pass+sig、房间号、座位 token）只在服务端校验，前端传的只是「申请」。
本文件最容易踩的坑：
  - do_POST 的分支按路径顺序匹配，新接口必须放在末尾 `/api/` 兜底之前。
  - 新增游戏接口不要加在这里，落到 gq/games/<game>.py 再 register()。
"""
import hashlib
import hmac
import json
import math
import os
import random
import re
import sqlite3
import sys
import threading
import time
import traceback
import uuid
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from gq.auth import (ACCESS_CODE, AUTH_FAILS, AUTH_LOCK, AUTH_MAX_FAILS, GATE_SIG,
                     PBKDF2_ITERS, REG_CAP, SECRET, gate_cookie_ok, gate_note_fail,
                     gate_note_ok, gate_throttled, hash_pw, pass_id, sign, valid_uid)
from gq.economy import record as economy_record
from gq.games import memory as mem
from gq.games import mines as mn
from gq.games import breakout as bk
from gq.games import hongbao as hb
from gq.games import duel as duel_mod
from gq.games import rogue as rogue_game
from gq import gacha, flags, playlog
from gq.registry import GAMES, ROOM_GAMES


# 「进入游戏 / 开新局」的动作名：entry 模式只拦这些，放行进行中局。
# 各游戏路由都落在这套命名约定里（new/create/join/start/again/rematch）；
# 新游戏若用新动词，加进这里即可（tests/flags_tests.py D 段锁住 entry 语义）。
ENTRY_ACTIONS = frozenset({
    "new", "create", "join", "start", "start_again", "again", "rematch", "autojoin", "quick",
})


def _maint_entry(game):
    """维护条目 {mode, reason}：flags 优先，state.maintenance 兜底（半迁移状态）。

    state 里的旧条目没有 mode，按 hard（安全默认）——启动迁移后正常不会走到这里。
    """
    ent = flags.maint_entry(game)
    if ent:
        return ent
    mt = load_state().get("maintenance", {}).get(game)
    if mt and mt.get("on"):
        return {"mode": "hard", "reason": str(mt.get("reason") or "维护中，稍后再来")}
    return None


def _maint_check(game, action=None, state=False):
    """Maintenance gate: returns 503 body dict or None. Toggle via ops.py maint
    （2026-11-16 在线化：写 data/flags.json，≤1 秒生效，不再停服）。

    两档语义：
      - hard：整局全拦（紧急止血，旧行为）；
      - entry：只拦「进入 / 开新局」（action 命中 ENTRY_ACTIONS），放行进行中局的
        GET state 轮询与局内动作——计划更新时先开 entry，等现有局打完再重启，
        重启后旧局数据照常在盘上，玩家刷新即可继续。
    `state=True` 表示 GET /api/{game}/state 轮询（entry 下放行）。
    """
    if game not in GAMES:
        return None
    ent = _maint_entry(game)
    if not ent:
        return None
    if ent["mode"] == "entry":
        # 局内轮询、局内动作都放行；只有「进入口」动作被拦
        if state or (action is not None and action not in ENTRY_ACTIONS):
            return None
    return {"error": ent["reason"], "maintenance": True}


def write_flags_file(maint, features=None):
    """原子写 data/flags.json（线程唯一 tmp + os.replace，与 save_state 同手法）。

    调用方只有两处：启动迁移（_migrate_maint_to_flags）与 ops.py maint——都不是
    请求路径。gq.flags 本体只读，写入口集中在这里，格式永远一致。"""
    payload = {"maintenance": maint or {}, "features": features or {}}
    tmp = "%s.%d.tmp" % (flags.FLAGS_PATH, threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, flags.FLAGS_PATH)


def _migrate_maint_to_flags():
    """启动一次性迁移：state.maintenance 里 on 的项搬进 flags.json，然后清空
    state.maintenance。调用点 = acquire_state_lock 之后、serve_forever 之前
    （独占锁在手，无并发风险）。

    两步不是跨文件事务：先写 flags 再清 state。极端情况下清 state 失败（磁盘满等）
    会留下「两边都 on」——行为一致不变，下次启动重迁移自愈；ops maint off 会在
    这种状态下打出提示。"""
    data = load_state()
    mt = data.get("maintenance") or {}
    if not isinstance(mt, dict):
        return
    fl_raw = {}
    try:
        with open(flags.FLAGS_PATH, encoding="utf-8") as f:
            fl_raw = json.load(f)
    except (ValueError, OSError):
        fl_raw = {}
    if not isinstance(fl_raw, dict):
        fl_raw = {}
    maint = fl_raw.get("maintenance") if isinstance(fl_raw.get("maintenance"), dict) else {}
    features = fl_raw.get("features") if isinstance(fl_raw.get("features"), dict) else {}
    moved = []
    for g, v in mt.items():
        if isinstance(v, dict) and v.get("on"):
            maint.setdefault(g, {"on": True, "reason": v.get("reason") or "维护中"})
            moved.append(g)
    if moved or not os.path.exists(flags.FLAGS_PATH):
        write_flags_file(maint, features)
    if mt:
        data["maintenance"] = {}
        save_state(data)
    if moved:
        print("maintenance 迁移到 %s：%s（state.maintenance 已清空）"
              % (flags.FLAGS_PATH, ", ".join(moved)))
from gq.rooms import (MAX_NAME, PASSIVE_GRACE,
                      PRESENCE, ROOM_ACTIVE_WINDOW, clean_game_rooms, ensure_host, find_player, game_rooms, is_gone, live_shared_room, resume_player, room_last_seen, settle_shared_room)
from gq.playlog import log_play
from gq.points import (
                     ACH_DEFS, ACH_TIERS, RXR_TIERS, add_report, avatar_of, check_ach,
                     curve_state, grant_daily, grant_repeat,
                     grant_solo, pass_display, pass_record, nameplate_of, report_fix_names,
                     rx_tier, set_appearance, st_inc, st_max, st_min, honor_of)
from gq.store import (LOCK, PERSONALITIES, QUESTIONS_DATA, ROOT, STICKER_DATA,
                      STICKER_IDS, STICKER_LABELS, STICKER_POOL, STICKERS, STATE,
                      TYPES_DATA, VALID_CARDS, StateReadError, StateWriteError, load_state, load_words, next_id,
                      normalize, refresh_master, registered_pass, save_state, today)

# 注册表装配（I-04 批次 A）：扫一遍 gq.games 包，游戏模块 import 即自注册。
# 新游戏 = 在 gq/games/ 落一个 py 文件（模块底部 register()），app.py 零编辑。
import pkgutil as _pkgutil
from gq.games import __path__ as _games_path
for _mod in _pkgutil.iter_modules(_games_path):
    if not _mod.name.startswith("_"):
        __import__("gq.games." + _mod.name)

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8787"))
MAX_MESSAGE = 1000
MAX_COMMENT = 140
MAX_BOARD = 200
MAX_SCORES = 300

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
STATIC_DIRS = {"vendor", "stickers", "js"}
STATIC_DATA = {"questions.json", "personalities.json", "trivia.json"}
# vendor/ 子目录只放行前端资源（牌面 .svg、第三方库 .js）。2026-11-13 收口：
# 原规则对 vendor/<子目录>/<任意文件> 全放行，导致 vendor/rapfi/ 下的引擎二进制、
# 10MB 权重、config.toml、compat/ 的 libc 全可被公网反复下载（白耗流量包）。
VENDOR_SUB_EXTS = (".svg", ".js")


def static_allowed(rel):
    """静态资源白名单：只放行 index.html、vendor//stickers//js/ 与三个公开题库文件。

    含 `..` 的路径一律拒绝；返回 False 时调用方统一回 404，不暴露「这个文件存在但你不许看」。
    为什么是白名单而不是黑名单：state.json（密码哈希/座位 token）、app.py（SECRET）、
    data/（卧底答案）都可能是早期实现里被直接读走的对象，见 docs/RULES.md 第 3 节。
    """
    parts = rel.replace("\\", "/").split("/")
    if ".." in parts:
        return False    # vendor/../state.json 这类三层穿越，路径检查拦不住
    if len(parts) == 1 and parts[0] in STATIC_EXACT:
        return True
    if len(parts) == 2 and parts[1] and parts[0] in STATIC_DIRS:
        return True
    if (len(parts) == 3 and parts[0] == "vendor" and parts[1] and parts[2]
            and parts[2].lower().endswith(VENDOR_SUB_EXTS)):
        return True     # vendor/mahjong/1m.svg：牌面这类静态资源包（仍禁 ..）
                        # 只认 .svg/.js；vendor/rapfi/ 的引擎与权重不对外
    if len(parts) == 2 and parts[0] == "data" and parts[1] in STATIC_DATA:
        return True
    return False


TOKENS = {}
TOO_SOON = {}   # key=(通行证或 IP) -> (上一次文本, 时间戳)，按人隔离（S-04）


RX_DAILY = 30   # 曲线批：次数墙 ×3（限流交给递减曲线，别让墙先把「上限晚点来」挡死）
RX_TIERS = ((250, 10), (400, 7), (10 ** 9, 4))
QUIZ_AWARD = 10
VISIT_AWARD = 5
GACHA_SSR_CEILING = 200   # 拍板口 13（2026-11-07 拍板）：距上次 SSR 攒满 200 抽必出，
                          # 计数在 st.gacha_pity，跨池共享；调这里 = 改保底强度
GACHA_DEDUPE_SEC = 1.0    # 批 2 P3：同人/同池/同档位 1 秒内的重复 POST 只扣一次
GACHA_RECENT = {}         # pid -> {"ts", "n", "pool", "cards"}；纯内存，进程重启即清

# ---------- R1（2026-11-08 拍板）：匿名通行证只读 ----------
# 未注册 pass 不能进对局 / 抽卡 / 抢红包；首页、排行榜、观战（不发分）保持只读。
# 门禁只有 `_reg_gate` 一处判定，do_POST 统一调用；拒绝体固定 403 + needRegister。
PLAY_ACTIONS = frozenset(("create", "join", "start", "next", "again", "rematch", "arm", "takeover"))
REG_ONLY_POSTS = frozenset((
    "/api/gacha/draw", "/api/hb/grab", "/api/quiz/done",
    "/api/reaction", "/api/mines/new", "/api/gomokuai/new",
    "/api/chimp/start", "/api/num/start", "/api/seq/start",
    "/api/rogue/new", "/api/breakout/new",
    "/api/farm/plant", "/api/farm/harvest", "/api/farm/steal", "/api/farm/redeem",
))
NEED_REGISTER_BODY = {"error": "注册后才能开始，注册后会自动回到这里",
                      "needRegister": True}


def _join_seats(data, game, payload):
    """这次 join 会不会占座（占座=进对局；只当观众放行）。房间不存在时留给正常 404。"""
    code = str(payload.get("room", "")).strip()
    room = game_rooms(data, game).get(code)
    if not isinstance(room, dict):
        return False
    tok = str(payload.get("token", ""))
    if game == "gomoku":
        if tok and tok in (room.get("black"), room.get("white")):
            return True
        return room.get("white") is None and not payload.get("spec")
    players = room.get("players") or []
    if tok and any(p.get("token") == tok for p in players):
        return True
    seats = GAMES[game]["max_players"]
    if game == "lianli":
        return sum(1 for p in players if not is_gone(p)) < seats
    if game == "draw":
        return len(players) < seats      # 画猜局中也能补座（L-01）
    if game == "spy":
        return room.get("status") in ("lobby", "over") and len(players) < seats
    if game == "liar" and room.get("phase") == "over":
        return any(p.get("left") and is_gone(p) for p in players)
    return room.get("status") == "lobby" and len(players) < seats


def _needs_registration(path, payload, data):
    """R1 唯一判定：这个写入口是否需要注册。只认「进对局」动作，读接口不进来。"""
    if path in REG_ONLY_POSTS:
        return True
    if not path.startswith("/api/"):
        return False
    parts = path[5:].split("/")
    if len(parts) != 2 or parts[1] not in PLAY_ACTIONS:
        return False
    # gomoku 有自己的路由、不在 ROOM_GAMES（房号避让单独补），门禁这里要显式带上
    if parts[0] not in ROOM_GAMES and parts[0] != "gomoku":
        return False
    if parts[1] == "join":
        return _join_seats(data, parts[0], payload)
    return True


def _token_pid(data, game, payload):
    """从房间座位或单人局 token 取回服务端已绑定的通行证身份"""
    tok = str(payload.get("token", ""))
    if not tok:
        return None
    if game in mem.START:
        session = mem.SESSIONS.get(tok) or {}
        return session.get("pid") if session.get("game") == game else None
    if game in ("mines", "breakout"):
        sessions = mn.SESSIONS if game == "mines" else bk.SESSIONS
        return (sessions.get(tok) or {}).get("pid")
    if game in ("rogue", "gomokuai"):
        return ((data.get(game) or {}).get("sessions", {}).get(tok) or {}).get("pid")
    code = str(payload.get("room", "")).strip()
    room = game_rooms(data, game).get(code)
    if not isinstance(room, dict):
        return None
    if game == "gomoku":
        sp = room.get("seatPass") or {}
        if tok == room.get("black"):
            return sp.get("black")
        if tok == room.get("white"):
            return sp.get("white")
        return (PRESENCE.get(code, {}).get("specs") or {}).get(tok, {}).get("pass")
    for p in room.get("players") or []:
        if p.get("token") == tok:
            return p.get("pid") or p.get("pass")   # 各房间有的存 pid、有的存 pass
    return None


def _reg_gate(handler, path, payload):
    """R1 唯一门禁：返回 True=放行。所有写入口都从这里过，端点内不要再复制判定。"""
    with LOCK:
        data = load_state()
    if not _needs_registration(path, payload, data):
        return True
    pid = pass_id(payload)
    if not pid:
        parts = path[5:].split("/")
        if len(parts) == 2 and (parts[0] in ROOM_GAMES or parts[0] == "gomoku"):
            pid = _token_pid(data, parts[0], payload)
    if pid and registered_pass(data, pid):
        return True
    handler._json(NEED_REGISTER_BODY, 403)
    return False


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
    """未过门禁的请求记一行 JSONL 到 access.log（超过 5MB 轮转到 .1）。

    只记 401 / 303 这类「门禁层」请求：过了门禁的 /api/state 每秒都在轮询，
    落盘会把真正可疑的端口扫描淹掉，所以它们只走 scan_count_ok 的内存计数。
    写日志失败必须静默——日志坏了不能把站点带崩。
    """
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
    """已过门禁的请求数（进程内计数，不落盘，仅用于粗看流量）。"""
    with _scan_lock:
        _scan_seen["ok"] += 1


def week_key():
    """ISO 周键（如 2026-W45）。周奖励与周榜的跨周清零都靠它，别换成自然月。"""
    y, w, _ = date.today().isocalendar()
    return "%04d-W%02d" % (y, w)


def grade_quiz(answers):
    """按答案重算特征卡（服务端权威版，防止前端自报结果）。

    每个选项给它 dims 里的每个类型 +1；平票时取「最后一题所选选项的第一个 dim」
    做裁决——与前端 grade() 同一口径，保证同答案在两端测出同一张卡。
    dims / lane 都从 data/questions.json、personalities.json 现读，改题库不用改这里。
    """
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


def pass_boot_accounting(data, pid):
    """通行证 boot 记账（调用方必须持 LOCK）：每日首访 +5 **只发给注册账号**。

    R2（2026-11-08）：首访额度 1 次/天只作阈值——当天重复 boot 不再归零，而是按统一
    发分口 ×0.3 向下取整（5 → 1）。匿名照旧 0（R1）。老数据零改动：不回收、不重算。
    """
    rec = pass_record(data, pid)
    reg = registered_pass(data, pid)
    bonus = 0
    if reg:
        already = rec.get("lastVisit") == today()
        bonus = grant_repeat(data, pid, VISIT_AWARD, over=already)
        if not already:
            rec["lastVisit"] = today()
    return rec, bonus, reg


def quiz_done_accounting(data, pid, answers, ip):
    """小测完成记账（调用方必须持 LOCK）：每周奖每 IP 每周一次，结果卡**每次完成都覆盖**。

    返回 (gain, results, rec)。P2 用户拍板：重测以最近一次为准（原实现只在首次写入
    quiz_card，导致重测后卡片永远停在第一次的结果）。
    R2（2026-11-08）：周奖额度只作阈值——越过后重测按 0.3 折算（10 → 3），不再到点归零。
    """
    rec = pass_record(data, pid)
    gain = 0
    # A-20：每周小测奖每 IP 每周只发一次（I-23 迎新同款护栏）——
    # 原来只看 pass 的 wk 标记，清 localStorage 换个新通行证就能再领
    wk = week_key()
    wk_ip = data.setdefault("quizWeekIP", {})
    for k in [k for k in wk_ip if not k.endswith(wk)]:
        del wk_ip[k]
    claimed = wk_ip.get(ip + "|" + wk)
    over = rec.get("wk") == wk or claimed is not None
    if rec.get("wk") != wk:
        rec["wk"] = wk
    if claimed is None:
        wk_ip[ip + "|" + wk] = pid
    gain = grant_repeat(data, pid, QUIZ_AWARD, over=over)
    results = grade_quiz(answers)
    rec["quiz_card"] = results["main"]
    if gain:
        tname = next((x.get("name") for x in TYPES_DATA if x.get("id") == results["main"]), results["main"])
        add_report(data, "{} 测出了「{}」".format(pass_display(data, pid), tname), pid)
    check_ach(data, pid, rec)
    # 统计批（2026-11-07）：测完一行——result 区分是否领到周奖励，extra 带结果卡
    log_play("quiz", pid, pass_display(data, pid),
             "week_bonus" if gain else "done", gain,
             extra={"card": results["main"]})
    return gain, results, rec


# ---------- 官方公告 / bug 汇报（2026-11-07 用户拍板：管理员 = 琉小凜） ----------
def admin_pids():
    """管理员白名单，每次请求读一次以便热生效；此文件不在 STATIC_DATA 白名单里，不会外泄。"""
    try:
        with open(os.path.join(ROOT, "data", "admins.json"), encoding="utf-8") as f:
            return set(json.load(f).get("pids", []))
    except (ValueError, OSError, AttributeError):
        return set()


def notice_list(data):
    """公告 + bug 汇报：未过期置顶在前，其余按新→旧，最多 12 条。"""
    now = time.time()
    kinds = [m for m in data.get("messages", []) if m.get("kind") in ("notice", "bug")]
    live = [m for m in kinds if m.get("pin_until", 0) > now]
    rest = [m for m in kinds if not (m.get("pin_until", 0) > now)]
    return (live[::-1] + rest[::-1])[:12]


def plays_stats(pid):
    """只读 plays.db：活跃天数 / 对局数 / 最爱玩法。库不在或查询失败一律给 0，不阻塞档案。"""
    out = {"activeDays": 0, "plays": 0, "favGame": ""}
    db = playlog.DB
    if not os.path.exists(db):
        return out
    try:
        con = sqlite3.connect(db)
        try:
            row = con.execute(
                "select count(distinct date(ts)), count(*) from plays where pid=?", (pid,)
            ).fetchone()
            out["activeDays"], out["plays"] = row[0] or 0, row[1] or 0
            fav = con.execute(
                "select game, count(*) c from plays where pid=? group by game order by c desc limit 1",
                (pid,)
            ).fetchone()
            if fav:
                out["favGame"] = fav[0]
        finally:
            con.close()
    except (sqlite3.Error, OSError):
        pass
    return out


def social_stats(data, pid, plays):
    """关系型统计：我发过多少留言 / 收到多少赞。只读 state，不改数据。"""
    msg_n, like_n = 0, 0
    for m in data.get("messages", []):
        # 公告 / bug 汇报不是闲聊留言，别混进「我发过多少条」
        if m.get("pid") == pid and not m.get("kind"):
            msg_n += 1
            like_n += len(m.get("likes", []))
    return {"msgCount": msg_n, "likeGot": like_n,
            "activeDays": plays["activeDays"], "plays": plays["plays"],
            "favGame": plays["favGame"]}


def public_feed(data):
    """首页闲聊流：剔掉带角色认领（card）和公告/bug（kind）的留言——后两者走 notices。"""
    return [m for m in data["messages"] if not m.get("card") and not m.get("kind")]


def ranked(scores):
    """原始成绩 → 每个身份只留最好的一条（新条目按 k，老条目按名字回退）。

    ms 必须是数字且排除 bool：Python 里 True 是 int，不挡的话会被当成 1ms 冠军。
    """
    best = {}
    for s in scores:
        if not isinstance(s, dict):
            continue
        name = str(s.get("name", "")).strip()
        ms = s.get("ms")
        if not name or not isinstance(ms, (int, float)) or isinstance(ms, bool):
            continue
        ms = int(ms)
        # 分组键：新条目带 k（pass id / anon:token）= 同一身份取最好成绩；
        # 老条目没有 k，按名字回退（历史数据兼容）
        key = s.get("k") or ("name:" + name)
        if key not in best or ms < best[key][0]:
            best[key] = (ms, name)
    out = [{"name": v[1], "ms": v[0], "k": k} for k, v in best.items()]
    out.sort(key=lambda x: x["ms"])
    return out


def too_soon(key, text):
    """同一身份 10 秒内重复提交同一文本 → True（挡双击与「再点一次」）。

    S-04：按 (通行证 or IP) 分桶，别人发过同一句「1」不会再误伤你。
    """
    now = time.time()
    prev = TOO_SOON.get(key)
    if prev and text == prev[0] and now - prev[1] < 10:
        return True
    TOO_SOON[key] = (text, now)
    return False






















def _game_tier(g, *args):
    """按游戏名查注册表里的段位函数；没注册 tier_fn 的游戏返回 None（前端显示「—」）。"""
    # 段位声明随游戏走（I-04 批次 C）：游戏模块 register(tier_fn=...)，这里查表
    ent = GAMES.get(g)
    return ent["tier_fn"](*args) if ent and ent.get("tier_fn") else None


def tiers_view(st):
    """档案页段位总览：旧五件 + 新四件。

    扫雷只认「已有最佳成绩的最高难度」（综合口径只在个人资料里用）；记忆三件按生涯最高。
    """
    # 档案页段位总览：旧五件 + 新四件（记忆三件按生涯最高，扫雷按已有最佳难度的那档）
    msec, mdiff = st.get("mines_best_inter"), "inter"
    if msec is None and st.get("mines_best_beg") is not None:
        msec, mdiff = st["mines_best_beg"], "beg"
    if msec is None and st.get("mines_best_exp") is not None:
        msec, mdiff = st["mines_best_exp"], "exp"
    return {"gomoku": _game_tier("gomoku", st.get("gk_w", 0)),
            "duel": _game_tier("duel", st.get("duel_best")),
            "spy": _game_tier("spy", st.get("sp_w", 0)),
            "draw": _game_tier("draw", st.get("dw_g", 0)),
            "rx": rx_tier(st.get("rx_best")),
            "ddz": _game_tier("ddz", st.get("dz_w", 0) + st.get("dz_f", 0)),
            "mj": _game_tier("mj", st.get("mj_1", 0)),
            "chimp": mem.tier("chimp", st.get("chimp_best") or 0),
            "num": mem.tier("num", st.get("num_best") or 0),
            "seq": mem.tier("seq", st.get("seq_best") or 0),
            "mines": mn.tier(msec, mdiff)}


def board_view(data, msgs):
    """留言/公告出站前的显示名解析：库里存 pid，读的时候再解析。

    这样注册账号、改名之后，历史留言显示的名字会跟着变（不用回填旧数据）。
    """
    # messages/comments store the author's pass id; the display name is
    # resolved at read time, so registering or renaming updates old entries too
    out = []
    for m in msgs:
        m = dict(m)
        m["name"] = pass_display(data, m.get("pid"))
        m["h"] = honor_of(data, m.get("pid"))      # 荣誉标识（后台授予，没配 = null）
        cs = m.get("comments")
        if cs:
            m["comments"] = [dict(c, name=pass_display(data, c.get("pid")),
                                  h=honor_of(data, c.get("pid"))) for c in cs]
        out.append(m)
    return out





















class Handler(BaseHTTPRequestHandler):
    """单请求处理器。所有回包都过 _send/_json，头保持一致（伪装成 nginx、no-store）。"""

    def version_string(self):
        # Server header must not announce BaseHTTP/Python -- the whole gate
        # disguise (stock 401 everywhere) depends on looking generic
        return "nginx"

    def log_message(self, fmt, *args):
        # 关掉 stdlib 的访问日志：每个请求都打一行会把 journal 刷满，也没法区分扫描器
        pass

    def _gate(self):
        """进站口令门禁。True=放行；False=响应已经写好了（401，或口令正确时 303+种 cookie）。

        无 cookie 的请求一律回同一份「库存 401」：页面和 API 无差别，不泄露门后有东西。
        口令只从 query 的 `k=` 读；同一 IP 试错超限后连**正确**口令也一起吞掉，
        换取「猜错 / 被限流 / 没带口令」三种情况逐字节一致（见 docs/RULES.md 第 4 节）。
        """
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
        """统一回包：自己算 Content-Length、强制 no-store；HEAD 只回头不写 body。"""
        raw = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(raw)

    def _json(self, obj, code=200):
        """JSON 回包（ensure_ascii=False：中文原样下发，体积与可读性都更好）。"""
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _safe_path(self, url_path):
        """URL → 磁盘绝对路径。越出项目根返回 None（白名单之外的第二道闸）。

        只用 normpath 判断，不做 URL 解码：反斜杠/编码穿越在 Windows 上也拦得住。
        """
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

    # ---------- 请求护栏（2026-11-08 线上事故新增） ----------
    # 事故形态：save_state 在磁盘异常时 raise，异常冲出 do_POST 把连接直接炸断，
    # 前置隧道/代理包成**空 502**，前端只能显示「连不上了，稍后再试」——抽卡、
    # boot（刷一次掉一次登录）全中，真正原因（Errno 28 磁盘满 / 30 只读 / 13 权限）
    # 被吞得干干净净。护栏把每条请求包住：任何未捕获异常都回 500 JSON，
    # StateWriteError 单独给可读文案；完整栈照打 stderr（journalctl 可查）。
    def _crash_safe(self, fn):
        try:
            fn()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # 客户端先断了（关页、切网、轮询被取消、5G 抖一下）：写响应必然失败，
            # 栈里没有任何值得看的东西。2026-11-13 加——此前这类断连会打完整栈，
            # 一天 40+ 条把 journalctl 洗成一片红，真错误（如 AttributeError）反而
            # 要翻半天。静默丢弃，不写响应也不记日志。
            pass
        except (StateReadError, StateWriteError) as e:
            traceback.print_exc()
            try:
                message = ("服务器账本暂时无法读取，本次操作没有生效，请联系站长检查"
                           if isinstance(e, StateReadError) else
                           "服务器保存失败，本次操作没有生效，请联系站长检查磁盘/权限")
                self._json({"error": message}, 500)
            except Exception:
                pass
        except Exception:
            traceback.print_exc()
            try:
                self._json({"error": "服务器开小差了，请稍后再试（原因已记入服务端日志）"}, 500)
            except Exception:
                pass  # 响应可能已发出一半，连接上收不了尾就随它去

    def do_GET(self):
        self._crash_safe(self._do_get)

    def _do_get(self):
        """读路由：系统 GET 接口在前，静态文件在后（静态只走白名单）。"""
        path = self.path.split("?")[0]
        if not self._gate():
            return
        # data/*.json 热加载（2026-11-16）：只对过 gate 的请求刷新（未认证请求
        # 不许探到「文件刚被改过」这类侧信道）；1 秒节流在 refresh_master 内部
        refresh_master()
        if path == "/api/gate/code":
            # invite-link self-heal: anyone past the gate is authorized to know
            # the code, so let the frontend refill KINV when localStorage is empty
            self._json({"code": ACCESS_CODE})
            return
        if path == "/api/flags":
            # 运维开关只读下发（2026-11-16）：维护/特性 flag 本体在 data/flags.json，
            # ops.py maint 在线改、≤1 秒生效；给前端/监控当唯一事实源用
            self._json(flags.all_flags())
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
                       "hb": hb.public(data),
                       "notices": board_view(data, notice_list(data)),
                       "amIAdmin": bool(hb_pid and hb_pid in admin_pids())}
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
                caps = {"gomoku": 2, "duel": 2, "spy": 9, "draw": 8, "ddz": 3, "mj": 4, "liar": 4}
                for game in ("gomoku", "spy", "draw", "duel", "ddz", "mj", "liar"):
                    rooms = game_rooms(data, game)
                    clean_game_rooms(rooms, game)
                    for code, room in rooms.items():
                        # gomoku 房没有 players 字段，座位名在 blackName/whiteName；
                        # 其余游戏用 players 列表，left+grace 到期的算已离开
                        # I-31②③：names / avs / pids / nps 四个数组**按座位一一对齐**（原来 avs 把没设头像的
                        # 人滤掉了，前端 avs[i] 与 names[i] 会串位）；头像缺就交空串，前端 avImg 自己兜底首字。
                        if game == "gomoku":
                            _sp = room.get("seatPass") or {}
                            _sk = [k for k in ("black", "white") if room.get(k + "Name")]
                            names = [room.get(k + "Name") for k in _sk]
                            avs = [avatar_of(data, _sp.get(k)) for k in _sk]
                            pids = [_sp.get(k) or None for k in _sk]
                        else:
                            _ps = [p for p in (room.get("players") or [])
                                   if not is_gone(p, now)]
                            names = [p.get("name", "?") for p in _ps]
                            avs = [avatar_of(data, p.get("pass")) for p in _ps]
                            pids = [p.get("pass") or None for p in _ps]
                        nps = [nameplate_of(data, x) for x in pids]
                        hons = [honor_of(data, x) for x in pids]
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
                                    "names": names if alive else [],
                                    "avs": avs if alive else [],
                                    "pids": pids if alive else [], "nps": nps if alive else [],
                                    "hons": hons if alive else []})
                out.append({"game": "hb", "code": "", "n": hb.online_count(), "cap": 0,
                            "status": "official", "phase": None, "names": [], "pids": [], "nps": [],
                            "hons": [], "alive": True, "ended": False, "wait": 0})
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
        if path == "/api/gacha/pools":
            # 池列表 + UP 池预览（配置驱动：加池即出现，前端零改动）
            self._json(gacha.showcase())
            return
        # ---------- registry: /api/{game}/state 通用形态（I-04 批次 A，B 批起全部游戏走这里） ----------
        # 两种形态：state_fn 自定义（gomoku/duel/spy/draw，各有结算/清理逻辑），
        # 或 view+tick 通用形态（ddz/mj 及牌桌壳游戏）。惰性 tick：轮询即心跳。
        _sp = path.split("/")
        if len(_sp) == 4 and _sp[1] == "api" and _sp[3] == "state":
            _mt = _maint_check(_sp[2], state=True)
            if _mt:
                self._json(_mt, 503)
                return
            _ent = GAMES.get(_sp[2])
            if _ent and _ent.get("state_fn"):
                _ent["state_fn"](self)
                return
            if _ent and _ent.get("view"):
                qs = parse_qs(urlparse(self.path).query)
                code, token = qs.get("room", [""])[0], qs.get("token", [""])[0]
                with LOCK:
                    data = load_state()
                    room = live_shared_room(data, _sp[2], code)
                    if room is None:
                        PRESENCE.pop(code, None)
                        self._json({"error": "房间不存在，或已经过期"}, 404)
                        return
                    me = find_player(room, token) if token else None
                    now = time.time()
                    settled = settle_shared_room(data, _sp[2], room, code, now)
                    resumed = bool(me and resume_player(me, room, now))
                    ticked = bool(_ent["tick"] and _ent["tick"](room, data, now))
                    if ticked or resumed or settled:
                        save_state(data)
                    self._json({"state": _ent["view"](room, code, token, now, data=data)})
                return
        if path == "/api/leaderboard":
            qs = parse_qs(urlparse(self.path).query)
            board = qs.get("board", ["gomoku"])[0]
            if board == "farm":
                from gq.games.farm import _board as farm_board
                farm_pid = pass_id({"pass": qs.get("pass", [""])[0], "sig": qs.get("sig", [""])[0]})
                with LOCK:
                    farm_data = load_state()
                    rows, mine = farm_board(farm_data, farm_pid if registered_pass(farm_data, farm_pid) else None)
                self._json({"Rows": rows, "MyRank": mine})
                return
            lspan = qs.get("span", ["all"])[0]        # 拍板口 11：span=week = 本周最快副榜
            mdiff = qs.get("diff", ["inter"])[0]      # 扫雷三难度独立榜；breakout-dev 复用同字段（easy/normal/hard）
            if mdiff not in ("beg", "inter", "exp", "easy", "normal", "hard"):
                mdiff = "inter"
            lside = qs.get("side", ["ou"])[0]         # 欧非榜方向：ou=欧皇（idx 降序）/ chou=非酋（升序）
            with LOCK:
                data = load_state()
                rows = []
                wk = week_key()
                for pid, rec in data.get("passes", {}).items():
                    st = rec.get("st", {})
                    nm = pass_display(data, pid)
                    n_before = len(rows)          # 本拍是否新增了行（下面统一补荣誉标识）
                    if board == "pts":
                        # 积分总榜：签到/游戏/留言的通货，0 分的不占位
                        if rec.get("pts", 0) > 0:
                            rows.append({"name": nm, "pid": pid,
                                         "pts": rec.get("pts", 0),
                                         "cards": len(rec.get("owned", []))})
                    elif board == "gomoku" and st.get("gk_w", 0) + st.get("gk_l", 0) > 0:
                        # I-31①（2026-11-07 拍板）：胜率 = gk_w/(gk_w+gk_l) 不含平局（围棋惯例）；
                        # 门槛 胜+负 ≥10 才出 rate（仿 luck n≥10，防 1 战 100%），不足给 None 前端显示「—」
                        w_, l_ = st.get("gk_w", 0), st.get("gk_l", 0)
                        rows.append({"name": nm, "wins": w_, "tier": _game_tier("gomoku", w_),
                                     "w": w_, "l": l_,
                                     "rate": round(w_ * 100.0 / (w_ + l_)) if w_ + l_ >= 10 else None})
                    elif board == "duel":
                        # 手速榜口径（2026-11-07）：老纪录=到包值(含网络)、新纪录=本地 rt，
                        # 同一字段混存。duel_board_row 补 `cal` 标记（缺标记按旧口径 arrival），
                        # 前端据此加注，避免把两种口径排成一条「突然变快」的榜。
                        d_row = duel_mod.duel_board_row(st, lspan)
                        if d_row:
                            d_row["name"] = nm
                            if lspan != "week":
                                d_row["tier"] = _game_tier("duel", d_row["ms"])
                            rows.append(d_row)
                    elif board == "spy" and st.get("sp_w", 0) > 0:
                        rows.append({"name": nm, "wins": st["sp_w"], "tier": _game_tier("spy", st["sp_w"])})
                    elif board == "draw" and st.get("dw_g", 0) > 0:
                        rows.append({"name": nm, "guesses": st["dw_g"], "tier": _game_tier("draw", st["dw_g"])})
                    elif board == "ddz" and st.get("dz_w", 0) + st.get("dz_f", 0) > 0:
                        wins = st.get("dz_w", 0) + st.get("dz_f", 0)
                        rows.append({"name": nm, "wins": wins, "tier": _game_tier("ddz", wins)})
                    elif board == "mj" and st.get("mj_1", 0) > 0:
                        firsts = st["mj_1"]
                        rows.append({"name": nm, "firsts": firsts, "tier": _game_tier("mj", firsts)})
                    elif board == "rx" and lspan == "week":
                        if st.get("rx_wk") == wk and st.get("rx_week_best") is not None:
                            rows.append({"name": nm, "ms": st["rx_week_best"]})
                    elif board == "rx" and st.get("rx_best") is not None:
                        rows.append({"name": nm, "ms": st["rx_best"], "tier": rx_tier(st["rx_best"])})
                    elif board in ("chimp", "num", "seq") and st.get(mem.BEST[board]) is not None:
                        best = st[mem.BEST[board]]
                        rows.append({"name": nm, "level": best, "tier": mem.tier(board, best)})
                    elif board == "mines" and st.get("mines_best_" + mdiff) is not None:
                        secs = st["mines_best_" + mdiff]
                        # I-18：榜单 n/w 取分难度计数（综合口径只在个人资料显示）
                        mn_, mw = st.get("mines_n_" + mdiff, 0), st.get("mines_w_" + mdiff, 0)
                        rows.append({"name": nm, "secs": secs, "diff": mdiff, "tier": mn.tier(secs, mdiff),
                                     "n": mn_, "w": mw,
                                     "rate": round(mw * 100.0 / mn_) if mn_ else None})
                    elif board == "rogue" and st.get("rogue_best_depth") is not None:
                        # 肉鸽牌局榜：最深层数（st_max rogue_best_depth，§0 积分口径拍板）
                        rows.append({"name": nm, "depth": st["rogue_best_depth"]})
                    elif board == "rogue_hand" and st.get("rogue_max_hand") is not None:
                        # 肉鸽单次出牌最高伤害榜；hl=本人最佳一手的构筑快照
                        rows.append({"name": nm, "score": st["rogue_max_hand"],
                                     "hl": rogue_game.enrich_hand_highlight(
                                         st.get("rogue_max_hand_hl"))})
                    elif board == "rogue_cc" and st.get("rogue_cc_risk_best", 0) > 0:
                        # 肉鸽危机合约榜（2026-11-19 用户拍板）：最高风险等级
                        # （自然终局写入 st_max），同分按最深抵达排
                        rows.append({"name": nm,
                                     "risk": st["rogue_cc_risk_best"],
                                     "depth": st.get("rogue_best_depth", 0)})
                    elif board == "rogue_stake" and st.get("rogue_stake_clear", 0) > 0:
                        # 肉鸽赌注榜：打穿主局时达到的最高赌注 num，同档按最深
                        rows.append({"name": nm,
                                     "stake": st["rogue_stake_clear"],
                                     "depth": st.get("rogue_best_depth", 0)})
                    elif board == "rogue_chal" and st.get("rogue_challenge_done_n", 0) > 0:
                        # 肉鸽挑战榜：已完成的挑战个数（去重）
                        rows.append({"name": nm,
                                     "done": st["rogue_challenge_done_n"]})
                    elif board == "bkn" and st.get("bkn_best_" + mdiff) is not None:
                        # 弹球消砖块榜（breakout-dev）：分难度最高分 + 局数/胜率（口径同 mines I-18）
                        bk_, bw = st.get("bkn_n_" + mdiff, 0), st.get("bkn_w_" + mdiff, 0)
                        rows.append({"name": nm, "score": st["bkn_best_" + mdiff], "diff": mdiff,
                                     "tier": _game_tier("breakout", st["bkn_best_" + mdiff], mdiff),
                                     "n": bk_, "w": bw,
                                     "rate": round(bw * 100.0 / bk_) if bk_ else None})
                    elif board == "luck":
                        n, ssr = st.get("gacha_n", 0), st.get("gacha_ssr", 0)
                        if n >= 10:
                            rows.append({"name": nm, "n": n, "ssr": ssr,
                                         "idx": round((ssr / n) / gacha.luck_base(st), 2)})
                    # 荣誉标识：本拍新增的那行统一挂上（各分支字段不同，这里只补一个 h）
                    if len(rows) > n_before:
                        rows[-1]["h"] = honor_of(data, pid)
                if board == "pts":
                    rows.sort(key=lambda x: -x["pts"])
                elif board in ("duel", "rx"):
                    rows.sort(key=lambda x: x["ms"])   # span=week 分支同 ms 排序,走这里
                elif board in ("chimp", "num", "seq"):
                    rows.sort(key=lambda x: -x["level"])
                elif board == "mines":
                    rows.sort(key=lambda x: x["secs"])
                elif board == "luck":
                    # I-27：欧皇榜 idx 降序；非酋榜（side=chou）升序——必须在服务端排，Top10 截断后前端翻转让不得
                    rows.sort(key=(lambda x: x["idx"]) if lside == "chou" else (lambda x: -x["idx"]))
                elif board == "draw":
                    rows.sort(key=lambda x: -x["guesses"])
                elif board == "mj":
                    rows.sort(key=lambda x: -x["firsts"])
                elif board == "rogue":
                    rows.sort(key=lambda x: -x["depth"])
                elif board == "rogue_hand":
                    rows.sort(key=lambda x: -int(x.get("score") or 0))
                elif board == "rogue_cc":
                    rows.sort(key=lambda x: (-int(x.get("risk") or 0),
                                             -int(x.get("depth") or 0)))
                elif board == "rogue_stake":
                    rows.sort(key=lambda x: (-int(x.get("stake") or 0),
                                             -int(x.get("depth") or 0)))
                elif board == "rogue_chal":
                    rows.sort(key=lambda x: -int(x.get("done") or 0))
                elif board == "bkn":
                    rows.sort(key=lambda x: -x["score"])   # 弹球消砖块（breakout-dev）：最高分降序
                else:
                    rows.sort(key=lambda x: -x["wins"])
            self._json({"rows": rows[:10] if board == "pts" else rows[:8]})
            return
        if path == "/api/reports":
            with LOCK:
                data = load_state()
                now = time.time()
                all_reps = data.get("reports", [])
                # 铭牌播报在 pin_until 之前一律置顶，不受「只取最近 12 条」影响；
                # 到期后自动回落到普通战报，不需要清理任务。
                pinned = [r for r in all_reps if r.get("pin_until", 0) > now]
                pinned.sort(key=lambda r: r.get("ts", 0), reverse=True)
                pinned = pinned[:3]
                normal = [r for r in all_reps if not (r.get("pin_until", 0) > now)][-12:]
                rows = pinned + normal
                self._json({"reports": [{"t": r.get("t", ""),
                                         "txt": report_fix_names(data, r.get("txt", "")),
                                         "pid": r.get("pid"),
                                         # nm 给前端在文本里定位名字用（战报是纯文本快照，
                                         # 前端把第一处当前名换成带荣誉装饰的名字）
                                         "nm": pass_display(data, r.get("pid")),
                                         "h": honor_of(data, r.get("pid")),
                                         "pin": 1 if r.get("pin_until", 0) > now else 0,
                                         "days": (int(math.ceil((r.get("pin_until", 0) - now) / 86400))
                                                  if r.get("pin_until", 0) > now else 0),
                                         "ts": r.get("ts", 0)}
                                        for r in rows]})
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
        self._crash_safe(self._do_post)

    def _do_post(self):
        """写路由统一入口：门禁 → 读 JSON → 注册名额护栏 → 按路径分发。

        顺序：先查门禁再解析 body——未认证请求必须一律 401，不能因为 body 不是
        对象就先回 400，把那层「不可区分」的伪装破坏掉（S-03 复核查出）。
        解析本身无副作用；真正的状态读改写全在各分支的 `with LOCK` 里。
        """
        path = self.path.split("?")[0]
        if not gate_cookie_ok(self.headers.get("Cookie", "")):
            # same stock 401 as _gate: unauthenticated POSTs must be
            # indistinguishable from any other locked path
            self._send(401, DENIED_HTML, "text/html")
            scan_note(self.client_address[0], "POST", path, 401,
                      ua=self.headers.get("User-Agent", ""))
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            self._json({"error": "bad request"}, 400)
            return
        # S-03：合法 JSON 但不是对象（[]/"x"/1）时后面 .get() 会抛 AttributeError，
        # 连接被直接重置；这里统一按坏请求回 400（仅限已认证请求）。
        if not isinstance(payload, dict):
            self._json({"error": "bad request"}, 400)
            return
        # data/*.json 热加载：与 do_GET 同口径，过 gate 才刷（未认证 POST 已在上面回 401）
        refresh_master()
        scan_count_ok()

        # 农场硬维护先于注册门禁，所有写请求统一返回维护状态
        if path in ("/api/farm/plant", "/api/farm/harvest", "/api/farm/steal", "/api/farm/redeem"):
            farm_maint = _maint_check("farm", action=path.rsplit("/", 1)[-1])
            if farm_maint:
                self._json(farm_maint, 503)
                return

        # R1（2026-11-08）：匿名通行证只读——进对局/抽卡/抢红包统一在这里拒（唯一门禁）。
        if not _reg_gate(self, path, payload):
            return

        # I-11：局内请求可凭座位或单人局 token 识别注册账号，满员也不影响已注册玩家
        if not pass_id(payload) and path not in ("/api/auth/login", "/api/pass/boot"):
            with LOCK:
                data = load_state()
                parts = path[5:].split("/")
                game = str(payload.get("game", "")) if path == "/api/room/leave" else parts[0]
                seat_pid = _token_pid(data, game, payload) if len(parts) == 2 else None
                anon_blocked = (len(data.get("users", {})) >= REG_CAP
                                and not registered_pass(data, seat_pid))
            if anon_blocked:
                self._json({"error": "注册名额已满（50/50），请登录已注册的账号再玩",
                            "full": True}, 403)
                return

        if path == "/api/hide":
            tid = str(payload.get("id", ""))
            if tid not in VALID_CARDS:
                self._json({"error": "未知卡片"}, 400)
                return
            with LOCK:
                data = load_state()
                # toggle 语义（A-16）：原来是单向追加、无撤销——misclick = 全站
                # 永久少一张速写，想恢复只能改 state.json
                if tid not in data["hidden"]:
                    data["hidden"].append(tid)
                else:
                    data["hidden"] = [x for x in data["hidden"] if x != tid]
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
                self._json({"error": "留言超过 1000 字"}, 400)
                return
            if sticker and sticker not in STICKER_IDS:
                self._json({"error": "没这张图"}, 400)
                return
            pid = pass_id(payload)
            if text and too_soon(pid or ("ip:" + self.client_address[0]), text):
                self._json({"error": "刚刚发过同样的内容，稍等一下"}, 429)
                return
            raw_card = payload.get("card")
            card = str(raw_card) if raw_card is not None else None
            if card not in VALID_CARDS:
                card = None
            raw_kind = str(payload.get("kind") or "").strip()
            kind = raw_kind if raw_kind in ("notice", "bug") else None
            # 官方公告只有管理员能发；bug 汇报所有群友都能发（用户 2026-11-07 拍板）
            if kind == "notice" and pid not in admin_pids():
                self._json({"error": "只有管理员能发官方公告"}, 403)
                return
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
                if kind:
                    msg["kind"] = kind
                    if kind == "notice":
                        msg["official"] = True
                        msg["pin_until"] = time.time() + 7 * 86400  # 公告置顶 7 天
                    else:
                        msg["bug_status"] = "open"
                data["messages"].append(msg)
                if len(data["messages"]) > MAX_BOARD:
                    # 与战报置顶同理：有效公告不能被后来的闲聊挤掉
                    now = time.time()
                    pinned = [m for m in data["messages"] if m.get("pin_until", 0) > now][-12:]
                    plain = [m for m in data["messages"] if not (m.get("pin_until", 0) > now)]
                    data["messages"] = plain[-(MAX_BOARD - len(pinned)):] + pinned
                save_state(data)
            # 首页闲聊与公告分两路下发，公告不再混进 feed
            self._json({"ok": True, "feed": board_view(data, public_feed(data)),
                        "notices": board_view(data, notice_list(data))})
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
            pid = pass_id(payload)
            if text and too_soon(pid or ("ip:" + self.client_address[0]), text):
                self._json({"error": "刚刚发过同样的内容，稍等一下"}, 429)
                return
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
                self._json({"error": "留言为空或超过 1000 字"}, 400)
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
                # 公告/bug 删除权（2026-11-07 用户拍板）：作者本人或管理员——
                # bug 是群友发的，管理员要能清理；公告作者必在白名单（能发才能删）
                if target.get("pid") != pid and pid not in admin_pids():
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
                hard = False
                if pid:
                    rec = pass_record(data, pid)
                    rec["name"] = name
                    st_min(rec, "rx_best", ms)  # 个人最快，成就和战绩页用
                    # 拍板口 11：本周最快副榜（跨周清零）
                    wk = week_key()
                    st_rx = rec.setdefault("st", {})
                    if st_rx.get("rx_wk") != wk:
                        st_rx["rx_wk"] = wk
                        st_rx["rx_week_best"] = None
                    st_min(rec, "rx_week_best", ms)
                    check_ach(data, pid, rec)   # 反应测试此前不评估成就，漏了这声
                    # 反应测试发放走统一漏斗（曲线批）：日 10 次 cap 不变，到账吃衰减；
                    # 次数用尽改发 1 分辛苦分，hardship 标记让前端弹专属提示而不是正常飘分
                    for ceiling, pts in RX_TIERS:
                        if ms <= ceiling:
                            flag = {}
                            gain = grant_daily(data, pid, "rx", RX_DAILY, pts, out=flag)
                            hard = bool(flag.get("hardship"))
                            break
                target = data["scores_avg"] if board == "avg" else data["scores"]
                # 榜条目绑身份：登录=通行证（显示注册名），匿名=「无名氏·尾4」。
                # 原来只按提交的名字记账，谁都能拿别人名字交一个 20ms 把人永久钉死
                if pid:
                    disp = pass_display(data, pid) or name
                    key = pid
                else:
                    disp = "无名氏·%s" % token[-4:]
                    key = "anon:" + token
                target.append({"name": disp, "ms": ms, "k": key})
                if len(target) > MAX_SCORES:
                    del target[:-MAX_SCORES]
                log_play("rx", pid, disp, board, ms)
                save_state(data)
                all_best = ranked(data["scores"])
                all_avg = ranked(data["scores_avg"])
            mine = all_avg if board == "avg" else all_best
            rank = next((i + 1 for i, s in enumerate(mine) if s.get("k") == key), None)
            best = next((s["ms"] for s in mine if s.get("k") == key), ms)
            self._json({
                "board": board,
                "scores": all_best[:20],
                "scoresAvg": all_avg[:20],
                "total": len(all_best),
                "totalAvg": len(all_avg),
                "rank": rank,
                "best": best,
                "ptsGain": gain,
                "hardship": hard,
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
                # I-11 护栏：注册名额上限 50（含 link 绑定，users 计数）
                if len(users) >= REG_CAP:
                    self._json({"error": "注册名额已满（50/50），暂时无法注册新账号"}, 403)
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
                    economy_record(data, 'welcome', Issued=180)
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

        if path == "/api/auth/profile":
            # 2026-11-14 用户拍板：已登录账号可自助改「用户名」（ID 是登录键，不改）。
            # 写两处：users.name 是账号真名，passes[pid].name 是 pass_display 的第一优先
            # （建房时会写），只改 users 会出现「改完名字没变」。
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "通行证无效，重新登录"}, 403)
                return
            name = str(payload.get("name", "")).strip()
            if not name:
                self._json({"error": "名字不能为空"}, 400)
                return
            if len(name) > MAX_NAME:
                self._json({"error": "名字最多 %d 个字" % MAX_NAME}, 400)
                return
            if any(ch in name for ch in "\r\n\t"):
                self._json({"error": "名字里不能有换行或制表符"}, 400)
                return
            with LOCK:
                data = load_state()
                if not registered_pass(data, pid):
                    self._json({"error": "要先注册账号才能改资料", "needRegister": True}, 403)
                    return
                user = next((u for u in data.get("users", {}).values()
                             if (u or {}).get("pass") == pid), None)
                if user is None:  # users 里有这个 pass 却找不到记录 = 数据被手工改过
                    self._json({"error": "账号记录异常，找站长"}, 500)
                    return
                user["name"] = name
                pass_record(data, pid)["name"] = name
                save_state(data)
            self._json({"name": name})
            return

        if path == "/api/auth/password":
            # 改密码必须验旧密码（前端只做表单校验，真相在服务端）；旧密码错误复用
            # AUTH_FAILS 限流——否则这里就是一个绕过登录限流的爆破口。
            # 只换 salt+hash，pass 不变：其他设备上的登录态不会掉。
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "通行证无效，重新登录"}, 403)
                return
            old = str(payload.get("old", ""))
            new = str(payload.get("new", ""))
            if len(new) < 6:
                self._json({"error": "新密码至少 6 位"}, 400)
                return
            if len(new) > 64:
                self._json({"error": "新密码最多 64 位"}, 400)
                return
            now = time.time()
            fail = AUTH_FAILS.get(pid) or [0, 0]
            if fail[1] > now and fail[0] >= AUTH_MAX_FAILS:
                self._json({"error": "试太多次了，五分钟后再来"}, 429)
                return
            if fail[1] and fail[1] <= now:
                AUTH_FAILS.pop(pid, None)
            with LOCK:
                data = load_state()
                if not registered_pass(data, pid):
                    self._json({"error": "要先注册账号才能改密码", "needRegister": True}, 403)
                    return
                user = next((u for u in data.get("users", {}).values()
                             if (u or {}).get("pass") == pid), None)
                if user is None:
                    self._json({"error": "账号记录异常，找站长"}, 500)
                    return
                if not hmac.compare_digest(user["hash"], hash_pw(old, user["salt"])):
                    fail = AUTH_FAILS.setdefault(pid, [0, 0])
                    fail[0] += 1
                    if fail[0] >= AUTH_MAX_FAILS:
                        fail[1] = now + AUTH_LOCK
                        self._json({"error": "试太多次了，五分钟后再来"}, 429)
                        return
                    self._json({"error": "当前密码不对"}, 403)
                    return
                AUTH_FAILS.pop(pid, None)
                salt = os.urandom(16).hex()
                user["salt"] = salt
                user["hash"] = hash_pw(new, salt)
                save_state(data)
            self._json({"ok": True})
            return

        if path == "/api/pass/boot":
            # called once per page load: issues/verifies the pass and syncs points &
            # collection; 每日首访 +5 只发给注册账号（2026-11-07 拍板）
            pid = pass_id(payload)
            if not pid:
                pid = uuid.uuid4().hex
            with LOCK:
                data = load_state()
                degraded = False
                try:
                    rec, bonus, reg = pass_boot_accounting(data, pid)
                    earn_n, earn_rate = curve_state(rec)
                    save_state(data)
                except StateWriteError:
                    # 2026-11-08：写盘坏了也不把人挡在门外（线上事故：boot 一挂前端
                    # 就把会话重置成匿名 → 刷新一次掉一次登录）。身份/积分/图鉴照常
                    # 下发（只读），每日首访奖励这次不发，degraded 给前端留痕。
                    # 重读一份 state：把 accounting 已改到内存、但没落盘的账全部丢弃，
                    # 保证回的 pts/owned 与磁盘上的真实账本一致。
                    traceback.print_exc()
                    data = load_state()
                    rec = pass_record(data, pid)
                    bonus, reg = 0, registered_pass(data, pid)
                    earn_n, earn_rate = curve_state(rec)
                    degraded = True
            user_name = user_uid = None
            if reg:
                for key, u in data.get("users", {}).items():
                    if (u or {}).get("pass") == pid:
                        user_name = u.get("name") or key
                        user_uid = u.get("display") or key
                        break
            # earn = 今日名义累计 + 下一笔边际发放率（0 = 已到顶档之上，每次固定 +1）
            body = {"pass": pid, "sig": sign(pid), "pts": rec["pts"],
                    "honor": honor_of(data, pid),
                    "owned": rec.get("owned", []), "bonus": bonus, "reg": reg,
                    "earn": {"nominal": earn_n, "rate": earn_rate}}
            if degraded:
                # 只在降级时出现：正常路径与 regress 基线逐字节一致（前端 undefined=falsy）
                body["degraded"] = True
            if reg:
                # 身份以服务端为准：本地 authed/name 丢了也能在刷新后恢复登录态
                body.update({"name": user_name, "uid": user_uid})
            self._json(body)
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
                gain, results, rec = quiz_done_accounting(
                    data, pid, answers, self.client_address[0])
                save_state(data)
            self._json({"ok": True, "gain": gain, "pts": rec["pts"], "results": results})
            return

        if path == "/api/gacha/draw":
            # the whole economy lands here: server-side rates, pity, ownership
            # （I-04 批次 C：概率/价格/池成员在 data/gacha.json，引擎 gq.gacha；
            #   pool 参数选池，缺省 base——加池改配置，不改这里）
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "通行证无效，刷新页面重来"}, 403)
                return
            n = payload.get("n")
            n = 1 if n == 1 else (10 if n == 10 else 0)
            if not n:
                self._json({"error": "一次只能抽一张或十张"}, 400)
                return
            try:
                _pool_name, _pool_ent = gacha.pool(str(payload.get("pool", "")) or None)
            except KeyError:
                self._json({"error": "没有这个卡池"}, 400)
                return
            cost = gacha.cost(_pool_ent, n)
            with LOCK:
                data = load_state()
                rec = pass_record(data, pid)
                now = time.time()
                # 批 2 P3：双击兜底。前端已有 in-flight 锁，但请求毫秒级返回时第二次
                # click 会落在锁释放之后，仍可能发第二次 POST。同人/同池/同档位 1 秒内
                # 只扣一次；第二次回放第一份 cards（余额/图鉴按当前状态重算），不重复出货。
                hit = GACHA_RECENT.get(pid)
                if (hit and now - hit["ts"] < GACHA_DEDUPE_SEC
                        and hit["n"] == n and hit["pool"] == _pool_name):
                    self._json({"cards": hit["cards"], "pts": rec["pts"],
                                "owned": rec.get("owned", []), "dedupe": True})
                    return
                for k in [k for k, v in GACHA_RECENT.items() if now - v["ts"] > 30]:
                    del GACHA_RECENT[k]
                if rec["pts"] < cost:
                    self._json({"error": "积分不够，先去下棋或测反应"}, 400)
                    return
                rec["pts"] -= cost
                economy_record(data, 'gacha', Recovered=cost)
                rarities = [gacha.pick_rarity(_pool_ent) for _ in range(n)]
                if n == 10 and not any(r in ("SR", "SSR") for r in rarities):
                    rarities[9] = "SR"  # pity: ten-pull guarantees SR or better
                # SSR 天井（拍板口 13，2026-11-07 拍 200 抽）：st.gacha_pity 记「距上次
                # SSR 攒了几抽」，攒满 200 的那一抽必出 SSR（十连内落点精确到第 N 张）。
                # 没有它 4 张老 SSR 单张期望 ≈280 抽，图鉴收藏家形同虚设
                pity = int((rec.get("st") or {}).get("gacha_pity", 0))
                for i, rar in enumerate(rarities):
                    pity += 1
                    if pity >= GACHA_SSR_CEILING:
                        rarities[i] = rar = "SSR"
                    if rar == "SSR":
                        pity = 0
                rec.setdefault("st", {})["gacha_pity"] = pity
                owned = set(rec.get("owned", []))
                cards = []
                for i, rar in enumerate(rarities):
                    cid = gacha.card_for(_pool_ent, rar)
                    if cid in owned:
                        refund = gacha.refund_for(_pool_ent, rar)
                        rec["pts"] += refund
                        economy_record(data, 'gacha', Refunded=refund)
                        cards.append({"id": cid, "rarity": rar, "dupe": True, "refund": refund})
                    else:
                        owned.add(cid)
                        rec["owned"] = sorted(owned)
                        cards.append({"id": cid, "rarity": rar, "dupe": False, "refund": 0})
                    # 统计批（2026-11-07 用户拍板）：逐抽一行——池名/第几张/重复与否，
                    # 欧非时间线与 UP 池出货率都从这查；result=稀有度，score=卡 id
                    log_play("gacha", pid, pass_display(data, pid), rar, int(cid),
                             extra={"pool": _pool_name, "i": i + 1,
                                    "dupe": cards[-1]["dupe"], "refund": cards[-1]["refund"]})
                st_inc(rec, "gacha_n", n)
                st_inc(rec, "gacha_n_" + _pool_name, n)   # 分池计数：欧气指数按实际抽池加权
                ssr_hit = sum(1 for c in cards if c["rarity"] == "SSR")
                if ssr_hit:
                    st_inc(rec, "gacha_ssr", ssr_hit)
                    st_inc(rec, "gacha_ssr_" + _pool_name, ssr_hit)
                    disp = pass_display(data, pid)
                    for c in cards:
                        if c["rarity"] == "SSR":
                            lb = STICKER_LABELS.get(c["id"], "No." + c["id"])
                            add_report(data, "{} 抽到了 SSR「{}」".format(disp, lb), pid)
                check_ach(data, pid, rec)
                save_state(data)
                # 记下这次结果，供 1 秒内的重复 POST 回放（内存态，不落盘）
                GACHA_RECENT[pid] = {"ts": now, "n": n, "pool": _pool_name,
                                     "cards": [dict(c) for c in cards]}
            self._json({"cards": cards, "pts": rec["pts"], "owned": rec["owned"]})
            return

        if path == "/api/pass/appearance":
            # 换装（I-02/I-04 批次 C）：槽位制，value=None 摘下；只收已拥有的贴纸
            pid = pass_id(payload)
            if not pid:
                self._json({"error": "通行证无效，刷新页面重来"}, 403)
                return
            slot = str(payload.get("slot", ""))
            value = payload.get("value")
            if value is not None and not isinstance(value, str):
                self._json({"error": "value 得是贴纸 id 或 null"}, 400)
                return
            with LOCK:
                data = load_state()
                rec = pass_record(data, pid)
                err = set_appearance(rec, slot, value)
                if err:
                    self._json({"error": err}, 400)
                    return
                save_state(data)
                self._json({"ok": True, "cosmetics": rec["cosmetics"]})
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
                luck_idx = round((ssr / n) / gacha.luck_base(st), 2) if n >= 10 else None
                quiz_name = None
                if rec.get("quiz_card"):
                    t = next((x for x in TYPES_DATA if x.get("id") == rec["quiz_card"]), None)
                    quiz_name = t.get("name") if t else rec["quiz_card"]
                have = set(rec.get("ach", []))
                achs = [{"id": k, "name": nm, "desc": ds, "unlocked": k in have,
                         "tier": ACH_TIERS.get(k, "")} for k, nm, ds in ACH_DEFS]
            social = social_stats(data, pid, plays_stats(pid))
            self._json({
                "name": pass_display(data, pid), "pts": rec.get("pts", 0),
                "honor": honor_of(data, pid),
                "cosmetics": rec.get("cosmetics", {}),
                "owned": len(rec.get("owned", [])), "total": len(STICKER_IDS),
                "st": st,
                "tiers": tiers_view(st),
                "luck": {"n": n, "ssr": ssr, "index": luck_idx},
                "social": social,
                "ach": achs, "quizCard": quiz_name,
                "quizCardId": rec.get("quiz_card"),  # I-20：前端凭 id 画出完整特征卡恢复结果页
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
                achs = [{"id": k, "name": nm, "desc": ds, "unlocked": True,
                         "tier": ACH_TIERS.get(k, "")}
                        for k, nm, ds in ACH_DEFS if k in have]
                self._json({
                    "name": pass_display(data, qpid), "pts": rec.get("pts", 0),
                    "honor": honor_of(data, qpid),
                    "cosmetics": rec.get("cosmetics", {}),
                    "owned": len(rec.get("owned", [])), "total": len(STICKER_IDS),
                    "quizCard": quiz_name,
                    "tiers": tiers_view(st),
                    "rx_best": st.get("rx_best"),
                    "st": st,
                    "ach": achs,
                })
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
            if game in ROOM_GAMES:   # 注册表名单（I-04 批次 A）：新游戏 register(room_game=True) 自行进入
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
                        if mode == "active":
                            ensure_host(room, code)
                        if result["removed"] and not room["players"]:
                            del game_rooms(data, game)[code]
                            PRESENCE.pop(code, None)
                        else:
                            room["activity"] = now
                        save_state(data)
            self._json(result)
            return

        # ---------- registry: /api/{game}/{action} 兜底分发（I-04 批次 A） ----------
        # 游戏路由住在各自模块、import 时自注册；这里查表转发，app.py 不再为单个游戏加分支
        if path.startswith("/api/"):
            parts = path[5:].split("/", 1)
            ent = GAMES.get(parts[0]) if len(parts) == 2 else None
            fn = ent["routes"].get(parts[1]) if ent else None
            if fn:
                _mt = _maint_check(parts[0], action=parts[1])
                if _mt:
                    self._json(_mt, 503)
                    return
                fn(self, payload)
                return

        self._json({"error": "not found"}, 404)


if __name__ == "__main__":
    from gq.store import acquire_state_lock, STATE
    # 同一份 state 只允许一个写实例（LOCK 是进程内锁，跨进程互覆数据会丢更新）；
    # 测试实例用 GQ_STATE=<路径> 换一份 state，见 gq/store.py。
    if not acquire_state_lock():
        sys.exit("state 已被另一实例锁定：%s.lock —— 同目录只能起一个写实例；"
                 "测试实例请用 GQ_STATE=<文件路径> 换一份 state 再起。" % STATE)
    try:
        _migrate_maint_to_flags()   # 维护开关在线化：旧 state.maintenance 搬进 flags.json
    except Exception:
        traceback.print_exc()       # 迁移失败不挡起服：_maint_check 仍有 state 兜底
    print("group-quiz running at http://%s:%d" % (HOST, PORT))
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
