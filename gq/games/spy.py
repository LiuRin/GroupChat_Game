# -*- coding: utf-8 -*-
"""gq.games.spy -- 谁是卧底（I-04 批次 B 自 app.py 原样迁入，行为零变化）

接入：模块底部 register() 自注册；create/join 等路由 fn(h, payload)，
state_fn 自定义 GET state（gomoku/duel/spy/draw 有各自的结算/清理逻辑，
不走 ddz/mj 的 view+tick 通用形态）。
"""
import random, time, uuid
from gq.auth import pass_id
from gq.playlog import log_play
from gq.points import avatar_of, nameplate_of, honor_of, add_report, check_ach, grant_daily, pass_record, st_inc
from gq.registry import register
from gq.rooms import MAX_NAME, PRESENCE, _clean_nick, alloc_code, beat, clean_game_rooms, ensure_host, find_player, game_rooms, heartbeat_stale, is_gone, live_shared_room, prune_members, resume_player, settle_shared_room
from gq.store import LOCK, load_state, load_words, save_state
from urllib.parse import parse_qs, urlparse


SPY_PLAYER_MAX = 8


def spy_alive(room):
    """还活着的人（只看 alive 位）。胜负判定用这个，不掺 left。"""
    return [p for p in room["players"] if p["alive"]]


def spy_active(room):
    """本轮还算数的人：活着且没主动离开。描述/投票的「到齐」按这个算。"""
    # players who are still in the round: alive AND not explicitly left
    return [p for p in spy_alive(room) if not p.get("left")]



def spy_check_over(room, data):
    # 退场（主动退出/掉线超时）的玩家不计入胜负：否则幽灵“存活”会直接改判
    alive = spy_active(room)
    spies = [p for p in alive if p["role"] == "spy"]
    civs = [p for p in alive if p["role"] == "civilian"]
    if not spies:
        room["winner"] = "civilian"
    elif len(spies) >= len(civs):
        room["winner"] = "spy"
    if room["winner"]:
        room["status"] = "over"
        room["endReason"] = None
        room["phase"] = None
        room["log"].append("胜负分晓：{}获胜！".format("平民" if room["winner"] == "civilian" else "卧底"))
        # G-06（批 3）：结算也只计「没离场」的人（left 位，含宽限内被动离开）。
        # 口径就是 not p.get("left")：不另造判断，也不排除已出局者（出局者仍是本局
        # 参与者，照旧拿参与分）。离场者**完全不发分**：不记 sp_n/sp_w、不进 _gains、
        # 不上战报；规则见 docs/RULES.md「卧底结算」。胜负本身仍按 spy_active 判。
        for p in room["players"]:
            if p.get("left"):
                continue
            win = (p["role"] == "civilian") if room["winner"] == "civilian" else (p["role"] == "spy")
            pts = 8 if room["winner"] == "civilian" else (12 if room["winner"] == "spy" else 0)
            if not win:
                pts = 2
            flag = {}
            granted = grant_daily(data, p.get("pass"), "sp", 15, pts, out=flag)  # 次数墙 5×3，曲线批
            if granted and p.get("token"):
                room.setdefault("_gains", {})[p["token"]] = granted
                if flag.get("hardship"):
                    room.setdefault("_hardship", {})[p["token"]] = True
            if p.get("pass"):
                rec = pass_record(data, p["pass"])
                st_inc(rec, "sp_n")
                if win:
                    st_inc(rec, "sp_w")
                log_play("spy", p["pass"], p["name"], "win" if win else "lose", pts)
        # 战报同样只点在场者：离场的卧底/平民不该以「被揪出的卧底」身份上榜
        if room["winner"] == "civilian":
            spy_names = "、".join(p["name"] for p in room["players"]
                                 if p["role"] == "spy" and not p.get("left"))
            add_report(data, "群友合力揪出了卧底 {}".format(spy_names))
        else:
            alive_spies = "、".join(p["name"] for p in room["players"]
                                    if p["role"] == "spy" and p["alive"] and not p.get("left"))
            add_report(data, "卧底 {} 笑到了最后".format(alive_spies))
        for p in room["players"]:
            if p.get("pass") and not p.get("left"):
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
            # G-01：tieCount 语义是「连续平票」，成功放逐一轮必须归零。
            room["tieCount"] = 0
            room["log"].append("第 {} 轮：{} 被放逐——{}".format(
                room["round"], out["name"], "是卧底！" if out["role"] == "spy" else "其实不是卧底"))
        else:
            room["log"].append("第 {} 轮：平票，无人放逐".format(room["round"]))
            room["tieCount"] = room.get("tieCount", 0) + 1
        spy_check_over(room, data)
        if room["status"] != "over" and room.get("tieCount", 0) >= 2:
            # 拍板口 16：平票 ≥2 次自动重新发词——长平票局「描述→平票→再描述」
            # 可无限死循环，且判重收紧后循环里连描述都写不出来
            room["log"].append("连续两轮平票，本局作废，自动重新发词")
            room["status"] = "over"
            room["endReason"] = "tie"   # P8：前端据此显示平票专属文案，不再复用「人数不足」
            room["winner"] = None
            room["phase"] = None
            room["deadline"] = 0
            room["log"].append("(房主点「再来一局」立刻重发新词)")
            return
        if room["status"] != "over":
            room["round"] += 1
            room["phase"] = "describe"
            room["desc"] = {}
            room["revealed"] = False
            room["votes"] = {}
            room["missed"] = []
            room["roundDesc"] = []
            room["deadline"] = time.time() + SPY_DESC_SECS



def spy_tick(room, data):
    # lazy enforcement on every state poll: dissolve shrunken rooms, force-open
    # stalled phases. returns True when the room changed (caller must save)
    if room["status"] != "playing":
        return False
    if len(spy_active(room)) < 3:
        room["status"] = "over"
        room["endReason"] = "short"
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
        # A-02:该交稿的人全部真断线（心跳 > PRESENCE_TTL 没动静）就提前开投，
        # 不然一人断网全场每轮陪熬满 90 秒（left 位只由 beacon/主动退出置位，够不着）
        if missing and room["code"] and all(
                heartbeat_stale(room, room["code"], p["token"], time.time()) for p in missing):
            room["missed"] = [p["token"] for p in missing]
            room["revealed"] = True
            room["phase"] = "vote"
            room["votes"] = {}
            room["log"].append("第 {} 轮：未交的 {} 已掉线，直接进投票".format(
                room["round"], "、".join(p["name"] for p in missing)))
            room["deadline"] = time.time() + SPY_VOTE_SECS
            return True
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



def spy_view(r, code, token, data=None):
    """房间视图。未结束时**不**下发任何人的 role/word（盲牌模式：自己也不知道身份）；
    结束后才回填，供结算页展示；`desc` 只在亮词/终局时给全文。"""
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
          "endReason": r.get("endReason"),
          "players": [], "desc": [], "serverNow": int(time.time() * 1000)}
    for i, p in enumerate(r["players"]):
        row = {"num": i, "name": p["name"], "av": avatar_of(data, p.get("pass")), "pid": p.get("pass") or None,
               "np": nameplate_of(data, p.get("pass")), "h": honor_of(data, p.get("pass")),
               "alive": p["alive"], "here": p["token"] in members,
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
        st["myHardship"] = bool((r.get("_hardship") or {}).get(token))
    return st



# ---------- spy 专属计时（共享房基建已上移 gq.rooms，I-04 批次 A） ----------
SPY_DESC_SECS = 90   # describe-phase countdown; expiry force-opens the round

SPY_VOTE_SECS = 60   # same for voting; non-voters count as abstain


def spy_create(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    name = str(payload.get("name", "")).strip()[:MAX_NAME]
    if not name:
        h._json({"error": "先起个名字"}, 400)
        return
    with LOCK:
        data = load_state()
        rooms = game_rooms(data, "spy")
        clean_game_rooms(rooms, "spy")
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
                       "players": [{"token": token, "name": name, "pass": pass_id(payload),
                                    "alive": True, "role": None, "word": None}],
                       "desc": {}, "revealed": False, "votes": {},
                       "log": [], "winner": None, "spyCount": 0}
        save_state(data)
    h._json({"room": code, "token": token, "state": spy_view(rooms[code], code, token, data=data)})
    return


def spy_join(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    name = str(payload.get("name", "")).strip()[:MAX_NAME]
    code = str(payload.get("room", "")).strip()
    tok = str(payload.get("token", ""))
    if not name:
        h._json({"error": "先起个名字"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "spy", code)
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
                h._json({"room": code, "token": tok, "state": spy_view(room, code, tok, data=data)})
                return
            if room["status"] == "lobby":
                # S-01 同写法：宽限已过、带旧 token 重进时不能再「删行后走新座」——
                # room["host"] 还指着被删掉的旧 token，房间会永久「等房主发牌」。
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
                h._json({"room": code, "token": token, "state": spy_view(room, code, token, data=data)})
                return
            h._json({"spectator": True, "room": code, "state": spy_view(room, code, None, data=data)})
            return
        # 终局（status=over）也发座：不然「来晚了挂成观战」的人永远出不来——
        # again 从不回 lobby，发词直接 playing
        # I-37（2026-11-07 用户报障）：同一通行证在一间房只占一个位——
        # 在座就还原会话（跨标签/重开页面），走掉了就清旧位落到下面的正常入座，
        # 别让同一个 pass 复制出第二个人自己跟自己玩。pass_id 验过 sig，不冒领。
        pid0 = pass_id(payload)
        _same = next((p for p in room["players"] if pid0 and p.get("pass") == pid0), None)
        if _same is not None:
            now = time.time()
            # 宽限过期后不能再把旧 token 发回去（left 没人清，describe/vote 会永远 403）。
            # 与 gq/rooms.py 的壳对齐：原位续座换新 token，房主身份一并交还；
            # lobby/playing/over 通用（旧 token 就是凭证，只换发不删行）。
            if is_gone(_same, now):
                # S-01 同写法：原位续座换新 token，房主身份一并交还（旧 token 就是凭证）。
                was_host = room.get("host") == _same["token"]
                token = uuid.uuid4().hex
                pid0 = pass_id(payload)
                if pid0:
                    pass_record(data, pid0)["name"] = _clean_nick(name)
                names = [p["name"] for p in room["players"] if p is not _same]
                if name in names:
                    cand = "%s·%s" % (name, (pid0 or uuid.uuid4().hex)[-4:])
                    while cand in names:
                        cand = "%s·%s" % (name, uuid.uuid4().hex[-4:])
                    name = cand
                old_pass = _same.get("pass")
                _same["token"] = token
                _same["name"] = name
                _same["pass"] = pid0 or old_pass
                resume_player(_same, room, now, force=True)
                if was_host:
                    room["host"] = token
                ensure_host(room, code)
                room["activity"] = now
                save_state(data)
                h._json({"room": code, "token": token, "state": spy_view(room, code, token, data=data)})
                return
            h._json({"room": code, "token": _same["token"],
                        "state": spy_view(room, code, _same["token"], data=data)})
            return
        if room["status"] not in ("lobby", "over") or len(room["players"]) >= SPY_PLAYER_MAX:
            h._json({"spectator": True, "room": code, "state": spy_view(room, code, None, data=data)})
            return
        token = uuid.uuid4().hex
        pid0 = pass_id(payload)
        if pid0:
            pass_record(data, pid0)["name"] = name
        # 同房重名自动加尾缀（与 rooms.py shell join 同规则）：投票按名指代才不歧义
        names = [p["name"] for p in room["players"]]
        if name in names:
            cand = "%s·%s" % (name, (pid0 or uuid.uuid4().hex)[-4:])
            while cand in names:
                cand = "%s·%s" % (name, uuid.uuid4().hex[-4:])
            name = cand
        room["players"].append({"token": token, "name": name, "pass": pid0,
                                "alive": True, "role": None, "word": None})
        # 同类第三处（宽限清理把座位删空 / host 悬空）：新进来的人得能接管房主，
        # 否则房间一直「等房主发牌」——与 G-03 同款补偿，口径统一走 ensure_host
        # （旧写法只看「在不在 players」，不看 left，会把离场幽灵继续当房主）。
        ensure_host(room, code)
        room["activity"] = time.time()
        save_state(data)
        h._json({"room": code, "token": token, "state": spy_view(room, code, token, data=data)})
    return


def spy_describe(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "spy", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在局里"}, 404)
            return
        if is_gone(me):
            h._json({"error": "你已经离开这局了"}, 403)
            return
        if room["status"] != "playing" or room["phase"] != "describe":
            h._json({"error": "现在不是描述环节"}, 400)
            return
        if not me["alive"]:
            h._json({"error": "你出局了，看戏就好"}, 403)
            return
        text = str(payload.get("text", "")).strip()[:40]
        if not text:
            h._json({"error": "描述不能为空"}, 400)
            return
        # 拍板口 16（2026-11-07）：判重只查本轮——原来 allDesc 全历史比对还带
        # 子串判定，后期轮次合法新说法被「换皮也算」拒收，长平票局会加速成死局
        norm = "".join(text.split()).lower()
        # P6（批 3）：判重只针对「当前有效提交」。改稿时先把自己上一条从集合里摘掉，
        # 否则弃稿仍占着词：A 交「红」再改「绿」，B 用「红」会被误判重复。
        rdesc = list(room.setdefault("roundDesc", []))
        prev = room.get("desc", {}).get(token)
        if prev is not None:
            old = "".join(str(prev).split()).lower()
            rdesc = [x for x in rdesc if x != old]
        if norm in rdesc:
            h._json({"error": "这说辞本轮有人说过了，来点新的"}, 400)
            return
        rdesc.append(norm)
        room["roundDesc"] = rdesc
        room["desc"][token] = text
        spy_advance(room, data)
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": spy_view(room, code, token, data=data)})
    return


def spy_vote(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "spy", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在局里"}, 404)
            return
        if is_gone(me):
            h._json({"error": "你已经离开这局了"}, 403)
            return
        if room["status"] != "playing" or room["phase"] != "vote":
            h._json({"error": "现在不是投票环节"}, 400)
            return
        if not me["alive"]:
            h._json({"error": "你出局了，看戏就好"}, 403)
            return
        target = payload.get("target")
        alive = spy_active(room)   # 退场者不是合法投票目标
        alive_nums = [i for i, p in enumerate(room["players"]) if p["alive"] and not p.get("left")]
        me_num = room["players"].index(me)
        if target == me_num:
            h._json({"error": "不能投自己"}, 400)
            return
        if target != "abstain" and (not isinstance(target, int) or isinstance(target, bool) or target not in alive_nums):
            h._json({"error": "投给在场的人"}, 400)
            return
        target_tok = "abstain" if target == "abstain" else room["players"][target]["token"]
        room["votes"][token] = target_tok
        spy_advance(room, data)
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": spy_view(room, code, token, data=data)})
    return


def spy_skip(h, payload):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    target = payload.get("target")
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "spy", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在局里"}, 404)
            return
        if is_gone(me):
            h._json({"error": "你已经离开这局了"}, 403)
            return
        if token != room["host"]:
            h._json({"error": "只有房主能跳过"}, 403)
            return
        if (not isinstance(target, int) or isinstance(target, bool)
                or target < 0 or target >= len(room["players"])
                or not room["players"][target]["alive"]):
            h._json({"error": "跳过在场的人"}, 400)
            return
        tp_tok = room["players"][target]["token"]
        if room["phase"] == "describe":
            room["desc"][tp_tok] = room["desc"].get(tp_tok, "")
        elif room["phase"] == "vote":
            # G-05（批 3）：skip 只对「还没投」的人生效——已提交的有效票不能被房主
            # 改成弃权，否则房主能单方面左右计票。
            if tp_tok not in room["votes"]:
                room["votes"][tp_tok] = "abstain"
        spy_advance(room, data)
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": spy_view(room, code, token, data=data)})
    return


def spy_state(h):
    """(I-04 批次 B 自 app.py 原样迁入)"""
    qs = parse_qs(urlparse(h.path).query)
    code, token = qs.get("room", [""])[0], qs.get("token", [""])[0]
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "spy", code)
        if room is None:
            PRESENCE.pop(code, None)
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        me = find_player(room, token) if token else None
        now = time.time()
        settled = settle_shared_room(data, "spy", room, code, now)
        if spy_tick(room, data):
            settled = True  # 倒计时强制推进 / 人数不足散局
        if settled or (me and resume_player(me, room, now)):
            save_state(data)
        h._json({"state": spy_view(room, code, token, data=data)})
    return


def spy_start_again(h, payload):
    """start/again 共用：发牌/重发（I-04 批次 B 自 app.py 原样迁入）"""
    path = h.path.split("?")[0]
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "spy", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        if is_gone(me):
            h._json({"error": "你已经离开这局了"}, 403)
            return
        # G-03：房主掉线被清走后 host 会悬空——先在现有座位里补一个，再校验身份；
        # 原来补偿写在 403 之后，永远走不到，房间会永久 403。统一走 ensure_host，
        # 不能抓 players[0]（那可能是已离场者或房主本人）。
        ensure_host(room, code)
        if token != room["host"]:
            h._json({"error": "等房主发牌"}, 403)
            return
        # a fresh deal drops players who left the previous match
        # G-02（批 3）：按 left 判，而不是 is_gone——is_gone 在 60 秒宽限内返回 False，
        # 被动掉线的人会被算进人数、发到身份，但在 spy_active 里又不在场：
        # 幽灵座位凑够 4 人开局，实际只有 3 人在玩。宽限期内也一律视为不在场。
        room["players"] = [p for p in room["players"] if not p.get("left")]
        if not room["players"]:
            h._json({"error": "房间里没人了"}, 400)
            return
        # 清座后再确认一次房主仍有效（被补上的人也可能刚被判离场）。
        ensure_host(room, code)
        # start = deal from the lobby; again = re-deal only after a finished
        # game -- without this guard a stale tab re-deals mid-game
        if path == "/api/spy/start" and room["status"] != "lobby":
            h._json({"error": "这局已经开了"}, 400)
            return
        if path == "/api/spy/again" and room["status"] != "over":
            h._json({"error": "这局还没结束"}, 400)
            return
        n = len(room["players"])
        # 拍板口 16：3 人局一票定局（猜拳化）+1 卧底 2 平民无博弈，禁开
        if n < 4:
            h._json({"error": "人不够，至少 4 人（3 人局一票就定胜负，已经禁了）"}, 400)
            return
        pairs = [w for w in load_words("spy") if isinstance(w, list) and len(w) == 2 and all(isinstance(x, str) and x.strip() for x in w)]
        if not pairs:
            h._json({"error": "词库空了，往 data/spy_words.json 加几对词"}, 400)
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
        room["tieCount"] = 0   # G-01：新一局平票计数从零开始，不能带到下一局
        room["phase"] = "describe"
        room["desc"] = {}
        room["allDesc"] = []   # 兼容字段保留
        room["roundDesc"] = []
        room["missed"] = []
        room["deadline"] = time.time() + SPY_DESC_SECS
        room["revealed"] = False
        room["votes"] = {}
        room["winner"] = None
        room["endReason"] = None
        room["_gains"] = {}   # 重开清上一局的结算缓存,不然次局结束弹的是旧数字
        room["_hardship"] = {}
        room["log"] = ["第 1 轮描述开始，每人一句（{} 个卧底在这局里）".format(spy_n)]
        room["activity"] = time.time()
        save_state(data)
        h._json({"state": spy_view(room, code, token, data=data)})
    return


_routes = {"create": spy_create, "join": spy_join, "describe": spy_describe, "vote": spy_vote, "skip": spy_skip, "start": spy_start_again, "again": spy_start_again}


# ---------- 段位（I-04 批次 C 自 gq/points.py 随游戏迁入） ----------
SPY_TIERS = ((10, "卧底之王"), (6, "影子老手"), (3, "面具客"), (1, "见习卧底"), (0, "吃瓜群众"))

def spy_tier(wins):
    """段位按生涯胜场（st.sp_w），阈值见 SPY_TIERS。"""
    for th, name in SPY_TIERS:
        if wins >= th:
            return name
    return "吃瓜群众"

register("spy", tier_fn=spy_tier, routes=_routes, state_fn=spy_state, room_game=True, max_players=SPY_PLAYER_MAX)
