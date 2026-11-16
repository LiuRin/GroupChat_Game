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
import re
import time
import uuid


def _clean_nick(name):
    """剥掉同房消歧尾缀（琉小凜·a12e → 琉小凜）。

    前端「暂离回桌」会把房内消歧名原样提交回来，直接写通行证档案会全局污染
    显示名（2026-11-07 琉小凜踩中）。消歧尾缀格式固定 = 「·4位hex」，玩家故意
    取这种名的概率可忽略。空名/剥完为空则原样返回。"""
    if not name:
        return name
    clean = re.sub(r"·[0-9a-f]{4}$", "", name)
    return clean if clean else name

from gq.auth import pass_id
from gq.points import pass_record, transfer_clamped
from gq.registry import GAMES, ROOM_GAMES
from gq.store import LOCK, load_state, save_state

# ---------- 常量（原 app.py 顶部常量区，随函数一起搬家） ----------
MAX_NAME = 16  # I-24：12→16（群友吐槽放不下名字；服务端截断与前端 maxlength 同步）

# ---------- I-11 牌桌下注 ----------
# 底注由房主开局时输入（0 = 无积分纯玩），全员在房间里可见。
# min/step 的用途：底注校验。麻将按（最终点数−25000)×底注÷25000 换算，
# 2026-11-07 起底注放宽为 5 的倍数（原 250 整倍数才保证整除）；除不尽时每人
# 四舍五入取最近整分（|误差|<0.5 分），余数由头名找平兜底，总和严格守恒。
# 斗地主 1:1:2 任何整数都整除，给个下限防手滑。
# maxloss = 开局余额门槛的倍数（斗地主地主侧最多输 2×底注；麻将最多输 1×底注）。
BET_RULES = {
    "ddz": {"min": 10, "step": 1, "maxloss": 2},
    "mj": {"min": 5, "step": 5, "maxloss": 1},
}


def parse_bet(game, payload, room=None):
    """解析并校验房主输入的底注。返回 (bet, None) 或 (None, 错误文案)。"""
    rule = BET_RULES.get(game)
    if rule is None:
        return 0, None
    raw = payload.get("bet")
    if raw is None or str(raw).strip() == "":
        return (room or {}).get("bet", 0) or 0, None   # 老客户端/没填：沿用上局
    try:
        bet = int(raw)
    except (ValueError, TypeError):
        return None, "底注得是整数"
    if bet < 0:
        return None, "底注不能是负数（0 = 无积分纯玩）"
    if bet == 0:
        return 0, None
    if bet < rule["min"]:
        return None, "底注最低 {} 分".format(rule["min"])
    if bet % rule["step"] != 0:
        return None, "底注得是 {} 的倍数".format(rule["step"])
    return bet, None


def check_bet_wealth(data, game, bet, players):
    """开局前余额门槛：积分不足以覆盖最大可能损失的人，这局开不了（I-11 护栏）。"""
    if bet <= 0:
        return None
    need = BET_RULES[game]["maxloss"] * bet
    for p in players:
        if not p.get("pass"):
            return "有积分下注的局，{} 得先登录通行证才能上桌".format(p["name"])
        if pass_record(data, p["pass"]).get("pts", 0) < need:
            return "{} 积分不够（底注 {}，最多可能输 {}）".format(p["name"], bet, need)
    return None


def settle_bets(data, pays, receives):
    """下注守恒分账（I-11）。pays = [(pid, 应付)]，receives = [(pid, 应收)]，
    两边按结算公式先算好、这里只负责搬运。

    余额不足按余额扣（transfer_clamped，输家不欠账）；实际流入的池子按应收
    比例分给收方（整数，余数给第一位）——全程只做转移，总量守恒。
    返回 {pid: 实际净变动}（正收负付，只有实际动了的人才在表里）。
    """
    net = {}
    table = data.get("passes", {})
    pays = [(pid, min(int(amt), max((table.get(pid) or {}).get("pts", 0), 0)))
            for pid, amt in pays if pid and int(amt) > 0]
    pays = [(pid, amt) for pid, amt in pays if amt > 0]
    receives = [(pid, int(amt)) for pid, amt in receives if pid and amt > 0]
    if not pays or not receives:
        return net
    pool = sum(a for _, a in pays)
    want_sum = sum(w for _, w in receives) or 1
    shares = [pool * w // want_sum for _, w in receives]
    shares[0] += pool - sum(shares)          # 整数余数归第一位（顺位最前）
    remaining = {rpid: share for (rpid, _), share in zip(receives, shares)}
    for ppid, amt in pays:
        left = amt
        for rpid, _ in receives:
            if left <= 0 or remaining.get(rpid, 0) <= 0:
                continue
            take = transfer_clamped(data, ppid, rpid, min(left, remaining[rpid]))
            if take > 0:
                net[ppid] = net.get(ppid, 0) - take
                net[rpid] = net.get(rpid, 0) + take
                left -= take
                remaining[rpid] -= take
    return net
# lifecycle: polls are heartbeats, so a room only dies after everyone has been
# away for the TTL. gomoku keeps its board longer (turn-based, worth resuming);
# the synchronous games reclaim a dead match instead of reviving ghosts.
SHARED_LOBBY_TTL = 10 * 60
START_OPT_KEYS = {"eastOnly", "ai"}   # 开局选项白名单：shell 只透传这些键（游戏自读自校验）
SHARED_PLAYING_TTL = 5 * 60
DUEL_PLAYING_TTL = 2 * 60
# 下面这些常量单位一律秒（TTL / 心跳新鲜度 / 断线宽限）；GAME_CAP 例外，是「每个游戏最多几个房」。
PRESENCE_TTL = 20       # heartbeat freshness for "someone is still here"
ROOM_ACTIVE_WINDOW = 90  # 大厅判定「房里还有人」的宽限：超过就没有心跳了
GAME_CAP = 16
PASSIVE_GRACE = 60   # an accidental disconnect keeps its seat/host for a minute

# ---------- 1. 在线心跳（连接层） ----------
# room code -> {"black"/"white": last poll ts, "leftB"/"leftW": left ts (0 = here),
#               "specs": {token: {"name": str, "seen": ts, "chatAt": ts}},
#               "chatB"/"chatW": last chat ts, "chat": [{"n": name, "t": text}]}
# 两套形状共存：共享牌桌只写 `members`（beat 写的 token→ts），gomoku 自己用
# black/white/leftB/leftW/specs/chat*。键都是房号，所以房号必须全局唯一（见 all_taken_codes）。
# 纯内存态：进程重启即空，所有「谁在线」的判断都会退化成「全都离线」。
PRESENCE = {}


def find_player(room, token):
    """按 token 找座位，返回座位 dict 或 None。token 是入座凭证：换了 token 就是新人。"""
    return next((p for p in room["players"] if p["token"] == token), None)


def is_gone(p, now=None):
    """是否已彻底离场：left 已置，且没有宽限（主动退出）或宽限已过（被动掉线）。

    宽限内返回 False——别拿它判「座位上没人」，它回答的是「这个人还算不算数」。
    """
    # a player is truly gone once they left with no grace (active exit) or with
    # an expired one (passive disconnect); inside the grace they still count
    if not p or not p.get("left"):
        return False
    return (now or time.time()) >= (p.get("grace_until") or 0)


def heartbeat_stale(room, code, token, now=None):
    """真断线检测（A-02）：left 位只有 beacon/主动退出会置，手机断网/杀后台
    永远不置——tick 判活改用心跳新鲜度（state 轮询即心跳）补上这一半。"""
    pres = PRESENCE.get(code) or {}
    last = (pres.get("members") or {}).get(token) or 0
    return (now or time.time()) - last > PRESENCE_TTL


def beat(pres, code, token):
    """记一次心跳（state 轮询即心跳）。只写内存、不进 state.json，也不持 LOCK。"""
    pres.setdefault("members", {})[token] = time.time()


def prune_members(pres):
    """清掉超时没心跳的成员（防止 PRESENCE 无限增长）。

    注意下面的 20 是字面量，跟 PRESENCE_TTL 同值但不同源——改常量不会同步到这里。
    """
    members = pres.get("members", {})
    now = time.time()
    for k in [k for k, v in members.items() if now - v > 20]:
        del members[k]


# ---------- 2. 共享房基建 ----------
def room_last_seen(room, code):
    """房间最后一次「有效活动」的 ts：动作时间与玩家心跳取最大。

    观战轮询刻意不算——两边座位都走了，房间就该被 TTL 回收。
    """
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
    """取（必要时建）data[game]["rooms"]，返回的是活引用，改完由调用方 save_state。

    旧数据里这个键可能不是 dict：就地重置成空表，别让脏数据把清理流程卡死。
    调用方必须持 LOCK（否则 load→改→save 之间会被别的线程覆盖）。
    """
    store = data.setdefault(game, {})
    if not isinstance(store, dict):
        store = data[game] = {}
    rooms = store.setdefault("rooms", {})
    if not isinstance(rooms, dict):
        rooms = store["rooms"] = {}
    return rooms


def all_taken_codes(data):
    """所有已占房号（gomoku + 每个房间游戏）：分配时统一避让。

    房号挂在各游戏自己的 rooms 下，但 PRESENCE 以房号为键，跨游戏撞号会互相踩。
    """
    taken = set(game_rooms(data, "gomoku").keys())
    for game in ROOM_GAMES:
        taken.update(game_rooms(data, game).keys())
    return taken


def alloc_code(data):
    """随机房号（4 位，1000–9999）：撞号就重抽，最多 50 次；抽不到返回 None。

    返回 None 是「房号空间快满了」，调用方必须当失败处理，不能拿去建房。
    """
    taken = all_taken_codes(data)
    for _ in range(50):
        cand = str(random.randint(1000, 9999))
        if cand not in taken:
            return cand
    return None


def shared_ttl(game, room):
    """房间回收 TTL（秒）：大厅/已结束留 SHARED_LOBBY_TTL；对局中先看注册表 playing_ttl，
    没注册再按游戏回退（duel 单独一档，其余用 SHARED_PLAYING_TTL）。"""
    # lobby / finished rooms linger so people can regroup; a live synchronous
    # match is reclaimed quickly once everyone has gone offline.
    if room.get("status") in ("lobby", "over", "results"):
        return SHARED_LOBBY_TTL
    ent = GAMES.get(game)
    if ent and ent.get("playing_ttl"):
        return ent["playing_ttl"]
    return DUEL_PLAYING_TTL if game == "duel" else SHARED_PLAYING_TTL


def shared_expired(game, room, code, now=None):
    """房间是否已超 TTL 没人。纯判断，不删——删除由调用方做（要连带清 PRESENCE）。

    AI 补位局特例（2026-11-12 拍板）：人类全部离场（含宽限已过的）就立刻判过期，
    不再让 AI 空转到 TTL——落座 AI 的房间才走这条，纯人类房维持原 TTL 语义
    （给手机断网的人留重连窗口）。宽限期内 is_gone=False，不会误杀刚掉线的人。
    """
    now = now or time.time()
    players = room.get("players") or []
    if players and any(p.get("bot") for p in players) and all(
            p.get("bot") or is_gone(p, now) for p in players):
        return True
    return now - room_last_seen(room, code) > shared_ttl(game, room)


def clean_game_rooms(rooms, game):
    """就地回收：先按 TTL 删过期房，再把数量压到 GAME_CAP 以内（超了淘汰最久没活动的）。

    两处删除都要连带 PRESENCE.pop——否则内存里的心跳会留下没人认领的房号。
    """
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
    """取房间；顺手把过期的删掉并落盘（命中过期会 save_state，是有副作用的读）。

    返回 None = 房间不存在或刚过期。调用方必须持 LOCK。
    """
    rooms = game_rooms(data, game)
    room = rooms.get(code)
    if room is not None and shared_expired(game, room, code):
        del rooms[code]
        PRESENCE.pop(code, None)
        save_state(data)
        return None
    if room is not None:
        # 读兜底：任何删人路径若又漏了补偿，取值/状态计算时也能当场纠正房主键，
        # 不至于因为一处遗漏导致整间房永久 403（第 11 处就是这么来的）。
        ensure_host(room, code)
    return room


def last_active_token(room, code):
    """房主候选人：优先还在轮询的人，其次最近出现过的未离场玩家；一个都没有返回 None。

    不能把房主交给已离场（left）的幽灵，否则房主键会指向没人能操作的座位。
    AI 座位同样排除（2026-11-12）：bot 没有心跳也没有操作能力，房主键落到它
    头上后「等房主开局」就永远 403——人类全走光时宁可让 host 悬空等下一位入座。
    """
    # host handover: prefer someone still polling, then the most recently seen
    # non-left player; never hand the room to a ghost
    pres = PRESENCE.get(code) or {}
    members = pres.get("members") or {}
    now = time.time()
    cands = [p for p in room["players"] if not p.get("left") and not p.get("bot")]
    if not cands:
        return None
    online = [p for p in cands if now - (members.get(p["token"]) or 0) <= PRESENCE_TTL]
    return max(online or cands, key=lambda p: members.get(p["token"], 0))["token"]


def resume_player(p, room, now=None, force=False):
    """撤销一次 left（宽限内回来，或 force=True 强制收回）。

    返回 True 表示真的复活了，调用方据此决定要不要 save_state；False = 什么都没改。
    顺手恢复「离开前是房主」的身份（was_host 标记）。
    """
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


def ensure_host(room, code=None):
    """统一房主补偿：host 必须指向一位**在座且未离场**的玩家。

    删人 / 清座 / 换 token 后一律走这里，别再内联改 host——S-01/G-03 反复漏修
    就是因为同一条规则散在 settle/join/start/draw/spy 各处。优先仍在轮询的座位
    （last_active_token 已排除 left 幽灵）；无人在座时先摘成 None，等新入座者接管。
    返回 True = 改过（调用方据此决定 save_state）。
    """
    host = room.get("host")
    seats = {p["token"] for p in room["players"] if not p.get("left")}
    if host and host in seats:
        return False
    nxt = last_active_token(room, code)
    if nxt:
        if nxt == host:
            return False
        room["host"] = nxt
        return True
    if host is not None:
        room["host"] = None
        return True
    return False


def settle_shared_room(data, game, room, code, now=None):
    """把「宽限已过」的离开者转成最终态，返回 True = 房间变了（调用方负责 save_state）。

    lobby/over/results 与 duel 的 armed/playing 可以整行删人；其余对局中只换房主，
    不删行——投票编号、画者索引都靠 players 的下标/顺序。
    """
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
    # 删人后房主键可能悬空；非 hard 分支里房主也可能已离场——统一在此补偿
    changed = ensure_host(room, code) or changed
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
        """建房：抽房号、房主入座（名字按 MAX_NAME 截断，登录了就顺手更新档案名）。"""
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
                pass_record(data, pid0)["name"] = _clean_nick(name)
            rooms[code] = factory(code, token, name, pid0)
            save_state(data)
            h._json({"room": code, "token": token,
                     "state": GAMES[game]["view"](rooms[code], code, token, data=data)})
        return

    def join(h, payload):
        """入座分支有先后：原 token / 同通行证续座 → 局间补空位 → 观战 → 新座，顺序不能重排

        先认原座保证刷新、换设备回来拿到的还是自己那把牌，而不是另开一个座位
        """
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
            pid0 = pass_id(payload)
            me = find_player(room, tok) if tok else None
            if me is None and pid0:
                me = next((p for p in room["players"] if p.get("pass") == pid0), None)
            if me:
                tok = me["token"]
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
                    # S-01：宽限已过、带旧 token 重进时不能再「删行后走新座」——
                    # room["host"] 还指着被删掉的旧 token，房间会永久「等房主开局」。
                    # 原位续座换新 token，房主身份一并交还（旧 token 就是凭证）。
                    was_host = room.get("host") == tok
                    token = uuid.uuid4().hex
                    pid0 = pass_id(payload)
                    if pid0:
                        pass_record(data, pid0)["name"] = _clean_nick(name)
                    names = [p["name"] for p in room["players"] if p is not me]
                    if name in names:
                        cand = "%s·%s" % (name, (pid0 or uuid.uuid4().hex)[-4:])
                        while cand in names:
                            cand = "%s·%s" % (name, uuid.uuid4().hex[-4:])
                        name = cand
                    old_pass = me.get("pass")
                    me["token"] = token
                    me["name"] = name
                    me["pass"] = pid0 or old_pass
                    resume_player(me, room, now, force=True)
                    if was_host:
                        room["host"] = token
                    room["activity"] = now
                    save_state(data)
                    h._json({"room": code, "token": token,
                             "state": GAMES[game]["view"](room, code, token, now, data=data)})
                    return
                elif room.get("phase") != "over":
                    h._json({"spectator": True, "room": code, "state": GAMES[game]["view"](room, code, None, now, data=data)})
                    return
            # 一手打完（phase=over，ddz/mj 约定）：优先把已离场（left 且宽限已过）的
            # 座位让给新人——不然「走一个喊人补」永远补不进，房间卡 2/3 只能等 TTL 重开
            if room["status"] != "lobby" and room.get("phase") == "over":
                # 原玩家重进优先补自己的空位，避免换到别人的座位又留下一行同账号
                vac = me if me is not None else next((p for p in room["players"]
                            if p.get("left") and is_gone(p)), None)
                if vac is not None:
                    token = uuid.uuid4().hex
                    now = time.time()
                    pid0 = pass_id(payload)
                    if pid0:
                        pass_record(data, pid0)["name"] = name
                    # 补座路径同 join 做重名尾缀——不然 A-10 的三路径全白做
                    names = [p["name"] for p in room["players"] if p is not vac]
                    if name in names:
                        cand = "%s·%s" % (name, (pid0 or uuid.uuid4().hex)[-4:])
                        while cand in names:
                            cand = "%s·%s" % (name, uuid.uuid4().hex[-4:])
                        name = cand
                    old_tok = vac.get("token")
                    for k in ("left", "left_at", "grace_until"):
                        vac.pop(k, None)
                    vac["token"] = token
                    vac["name"] = name
                    vac["pass"] = pid0 or (vac.get("pass") if me is not None else None)
                    # G-03：房主补偿统一走 ensure_host（不能只看 old_tok，也不能抓 players[0]）
                    ensure_host(room, code)
                    room["activity"] = time.time()
                    save_state(data)
                    h._json({"room": code, "token": token,
                             "state": GAMES[game]["view"](room, code, token, now, data=data)})
                    return
            # 满了或在局中进来 = 观战
            if room["status"] != "lobby" or len(room["players"]) >= seats:
                h._json({"spectator": True, "room": code, "state": GAMES[game]["view"](room, code, None, data=data)})
                return
            token = uuid.uuid4().hex
            pid0 = pass_id(payload)
            if pid0:
                pass_record(data, pid0)["name"] = _clean_nick(name)
            # 同房重名自动加尾缀（阿伟·x7k3）：spy 投票按名指代、ddz「你」标记按
            # name 匹配，重名会指代不明/双高亮
            names = [p["name"] for p in room["players"]]
            if name in names:
                cand = "%s·%s" % (name, (pid0 or uuid.uuid4().hex)[-4:])
                while cand in names:
                    cand = "%s·%s" % (name, uuid.uuid4().hex[-4:])
                name = cand
            room["players"].append({"token": token, "name": name, "pass": pid0, "score": 0})
            # 删空后的新座 / 房主悬空：统一补偿，房主键落到实际在座的人
            ensure_host(room, code)
            room["activity"] = time.time()
            save_state(data)
            h._json({"room": code, "token": token, "state": GAMES[game]["view"](room, code, token, data=data)})
        return

    def start(h, payload):
        """房主开局：校验身份/阶段/底注/人数，然后交给 start_fn 发牌。

        阶段校验放过 phase=over（「再来一局」走那条分支），其余非 lobby 一律拒绝。
        """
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
            # 拍板口 14（2026-11-07）：开局选项透传给游戏（麻将的东风战开关等）
            room["startOpts"] = {k: payload[k] for k in payload
                                 if k in START_OPT_KEYS and k not in ("room", "token", "bet")}
            now = time.time()
            # I-11：房主开局时定底注（0 = 无积分纯玩），全员可见；余额门槛不达标拒开
            bet, berr = parse_bet(game, payload, room)
            if berr:
                h._json({"error": berr}, 400)
                return
            # 门槛只查还在座位上的人：已离场的会在下面被清掉，别让幽灵的余额拦住开局
            alive_early = [p for p in room["players"] if not p.get("left")]
            werr = check_bet_wealth(data, game, bet, alive_early)
            if werr:
                h._json({"error": werr}, 400)
                return
            # AI 补位（2026-11-12 拍板）：注册 bot_fill 的游戏允许声明 startOpts.ai
            # 补空位开局；补位数必须盖住缺口，且 AI 不参与积分（有 AI 不设底注）。
            # 校验必须赶在 room["bet"] 落盘之前——不然被拒的这次开局会把底注
            # 残留在房间上，下一次「没填沿用上局」就继承了非法底注。
            alive = [p for p in room["players"] if not p.get("left")]
            short = seats - len(alive)
            if short > 0:
                if not (GAMES.get(game) or {}).get("bot_fill"):
                    h._json({"error": "{}要 {} 个人，还差 {}".format(display, seats, short)}, 400)
                    return
                try:
                    want = int((room.get("startOpts") or {}).get("ai") or 0)
                except (TypeError, ValueError):
                    want = 0
                if want < short:
                    # 单人直接开（2026-11-12 用户拍板：结算后点「再来一局」AI 自动
                    # 补位，不再要求手动把补位数调到缺口）；底注限制照旧单独拦。
                    want = short
                    room.setdefault("startOpts", {})["ai"] = want
                if bet:
                    h._json({"error": "有 AI 补位的局不设底注（AI 不参与积分）"}, 400)
                    return
            room["bet"] = bet
            if room.get("phase") == "over":
                # 再来一局：真正离开的人不再占座（alive 已是同一集合）
                room["players"] = alive
                ensure_host(room, code)
            room["players"] = alive
            ensure_host(room, code)   # 非 over 路径也会在这里丢掉 left 幽灵，房主键要同步收敛
            start_fn(room, now)
            room["activity"] = now
            save_state(data)
            h._json({"state": GAMES[game]["view"](room, code, token, now, data=data)})
        return

    return {"create": create, "join": join, "start": start}
