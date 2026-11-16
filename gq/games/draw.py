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
# 状态机：status（lobby/playing/over）× phase（None/picking/draw/reveal/over）。
# 收官只把 phase 置 over、status 留在 playing，所以已结束的房仍按对局中 5 分钟回收。
# 增量协议：state?since=N 回 strokes[N:]；服务端回包的 len 是权威条数。
import random
import time

from gq.games import PRESENCE, beat, find_player, is_gone, prune_members
from gq.playlog import log_play
from gq.points import avatar_of, nameplate_of, honor_of, add_report, check_ach, grant_daily, pass_record, st_inc
from gq.store import load_words

DRAW_PLAYER_MAX = 8
DRAW_ROUND_SECS = 90
DRAW_PICK_SECS = 60
DRAW_REVEAL_SECS = 8      # 揭底停留：看完词就自动轮到下一位，不用干等房主点按钮
HIT_SCORES = (8, 6, 4)     # 局内积分：第 1/2/3 个猜对，之后都 +2


def hit_score(n):
    """第 n 个猜对者的局内分（n 从 1 起）：前三名 8/6/4，之后一律 2。"""
    return HIT_SCORES[n - 1] if n <= len(HIT_SCORES) else 2


def draw_setup_game(room):
    """开局定总轮数 = 开局时在场人数（每人画一轮）。中途进来的人只能猜。"""
    room["totalRounds"] = max(1, len([p for p in room["players"] if not p.get("left")]))
    room["reactions"] = {}   # 作品反应按轮次存（拍板口：跟作品存档同生命周期），开局清空


def draw_players(room):
    return room["players"]


def draw_next_painter(room):
    """从当前画师往后找下一位未离场的玩家，返回其在 players 里的下标；全走光返回 None。"""
    # rotate past players who left; everyone gone -> None
    players = room["players"]
    n = len(players)
    for step in range(1, n + 1):
        idx = (room["painterIdx"] + step) % n
        if not players[idx].get("left"):
            return idx
    return None


def draw_candidates(k=3):
    """随机抽 k 个候选词；词库比 k 少就全给，空词库返回 []（调用方要能兜住空表）。"""
    words = [w.strip() for w in load_words("draw") if isinstance(w, str) and w.strip()]
    if not words:
        return []
    return random.sample(words, min(k, len(words)))


def draw_start_round(room, word):
    """选词完成 → 进入作画阶段。"""
    room["phase"] = "draw"
    # 答案只留在服务端，view 按角色决定发不发（画师 / reveal / 已结束）
    room["word"] = word
    # clearSeq 自增 = 换轮清板信号，客户端看到它变化就丢掉本地笔画重画
    room["strokes"] = []
    room["clearSeq"] = room.get("clearSeq", 0) + 1
    # 90 秒是服务端权威的作画窗口，客户端那个倒计时只负责显示
    room["roundEndsAt"] = time.time() + DRAW_ROUND_SECS
    room["feed"] = []
    room["hits"] = []
    room["correctToken"] = None
    room["correctName"] = None
    # 本轮每个 token 的到账分；reveal 时按 token 下发 myGain，每轮开始清空
    room["_gains"] = {}
    room["_hardship"] = {}
    # painterIdx 是绝对下标（只增不减、取模防越界）：对局中 players 不删行，下标才稳
    painter = room["players"][room["painterIdx"] % len(room["players"])]
    room["log"] = ["第 {} 轮：{} 来画（{} 秒）".format(room["round"], painter["name"], DRAW_ROUND_SECS)]


def draw_begin_picking(room):
    """上一轮结束 → 新画师选词阶段。"""
    room["phase"] = "picking"
    room["word"] = None
    room["roundEndsAt"] = None
    # 候选只下发给画师（view 里 is_painter 才带 candidates），猜的人看不到
    room["candidates"] = draw_candidates()
    # 60 秒不选由 draw_tick 替画师选 candidates[0]，保证不会卡在选词阶段
    room["pickingEndsAt"] = time.time() + DRAW_PICK_SECS
    room["strokes"] = []
    room["clearSeq"] = room.get("clearSeq", 0) + 1
    room["feed"] = []
    room["hits"] = []
    room["correctToken"] = None
    room["correctName"] = None
    room["_gains"] = {}
    room["_hardship"] = {}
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
    # 非候选 = 自定义词：服务端截到 16 字，别信前端 maxlength
    word = word[:16]
    if len(word) < 1:
        return "词不能为空"
    draw_start_round(room, word)
    return None


def draw_on_guess(room, data, me):
    """猜对：记名次、记分（局内 + 抽卡）、feed 隐藏答案。全员猜对则提前收轮。
    返回 (hit_n, iscore)。"""
    painter = room["players"][room["painterIdx"] % len(room["players"])]
    # 名次由服务端数 hits 得出：客户端只报「我猜对了」，报不了第几个
    hits = room.setdefault("hits", [])
    n = len(hits) + 1
    iscore = hit_score(n)
    me["score"] = me.get("score", 0) + iscore
    painter["score"] = painter.get("score", 0) + 2
    if n == 1:
        # correctToken 只在服务端留档，view 只下发 correctName（首个猜中的人）
        room["correctToken"] = me["token"]
        room["correctName"] = me["name"]
    gains = room.setdefault("_gains", {})
    hards = room.setdefault("_hardship", {})
    # 抽卡积分走 grant_daily：cap 45 = 每日 15 局 × 3；到账还会被收益曲线衰减，
    # 所以实际可能小于 8/4/6；次数用尽则改发 1 分辛苦分（g1/g2 仍为正）
    f1 = {}
    g1 = grant_daily(data, me.get("pass"), "dw", 45, 8 if n == 1 else 4, out=f1)  # 次数墙 15×3，曲线批
    if g1 and me.get("token"):
        gains[me["token"]] = gains.get(me["token"], 0) + g1
        if f1.get("hardship"):
            hards[me["token"]] = True
    if n == 1:
        f2 = {}
        g2 = grant_daily(data, painter.get("pass"), "dw", 45, 6, out=f2)
        if g2 and painter.get("token"):
            gains[painter["token"]] = gains.get(painter["token"], 0) + g2
            if f2.get("hardship"):
                hards[painter["token"]] = True
        # P2-17：首中后本轮还没收，战报不能带答案
        add_report(data, "{} 猜中了 {} 的画".format(
            me["name"], painter["name"]), me.get("pass"))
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
    # feed 只留尾部 40 条：前端按尾部指纹判新消息，封顶后新增才不会集体隐身
    del room["feed"][:-40]
    # 提前收轮口径：还在场、且不是画师的人都猜对了（与 _react_quorum 的「未离开」同口径）
    # 所有还在场的猜的人都猜对了 → 提前收轮
    active = {p["token"] for p in room["players"]
              if not p.get("left") and p["token"] != painter["token"]}
    if active.issubset({hit["token"] for hit in hits}):
        draw_end_round(room, data)
    return n, iscore


def draw_end_round(room, data):
    """收轮进 reveal：分已在每次猜对时结过，这里只收尾。"""
    painter = room["players"][room["painterIdx"] % len(room["players"])]
    room["phase"] = "reveal"
    # 只存不读：reveal 阶段 view 直接下发 word，这个副本目前没有消费方
    room["revealWord"] = room.get("word")
    # 8 秒揭底停留，到点由 draw_tick 自动轮转（不用等房主点「下一轮」）
    room["revealEndsAt"] = time.time() + DRAW_REVEAL_SECS
    hits = room.get("hits", [])
    if hits:
        names = "、".join(h["name"] for h in hits)
        room["log"].append("本轮 {} 人猜对（{}），词是「{}」".format(
            len(hits), names, room.get("word")))
    else:
        room["_gains"] = {}
        room["_hardship"] = {}
        room["log"].append("时间到，没人猜出来。词是「{}」".format(room.get("word")))


def draw_finish(room, data):
    """总轮数打满（或人都走光）：出排名、上战报、记游玩日志。"""
    room["phase"] = "over"
    # 注意：这里不把 status 改成 over——房间 TTL 仍按「对局中」算（rooms.shared_ttl），
    # view 里那些 `status != "playing"` 的兜底分支对 draw 也永远不会成立
    room["revealEndsAt"] = None
    # 名次表含已离场的人（分数停在离场那一刻），按局内积分降序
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
    # 注意：同样的「打满轮数收官 / 否则换画师」逻辑在 draw_start_next 里另抄了一份，
    # 改推进规则时两处都要动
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
        # is_gone 只看 left 位；heartbeat_stale 补「断网/杀后台时 left 永远不置位」那一半，
        # 判据 = PRESENCE.members 里该 token 最后轮询距今超过 PRESENCE_TTL（20 秒）
        if (is_gone(painter, now) or heartbeat_stale(room, room["code"], painter["token"], now)
                or now > room.get("pickingEndsAt", 0)):
            # 超时替画师选第一个候选；候选没了现抽；连词库都空才落这个占位词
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
        # 8 秒兜底：没人点反应也照常轮转，挂机的人卡不住场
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
        # 反应表 + phase 推进是 read-modify-write：必须在同一把锁里做完，
        # 否则两人同时点齐会各自 advance 一次，白白跳掉一轮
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
            # 推进算一次有效活动，别让刚开下一轮的房间被 TTL 当僵尸收走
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


def _mark_touch(room, seq):
    """记下刚被原地改写的 seq（带自增 tick）。

    不再用「最近 N 笔」的定长裁剪——那样一个轮询间隔里改动超过 N 笔就会丢终态。
    这里按 tick 记账，draw_view 只回发「上次该 token 拉取之后」改过的笔，
    且只清理所有观众都已看过的条目（见 draw_view 末尾）。

    P2（批 3）：同一 seq 反复覆盖只留最新一条——观众只关心终态。折叠后日志上限
    = 本轮被改写过的不同 seq 数（≤400 笔护栏），不会随覆盖次数线性膨胀、把
    state.json 撑大。"""
    tick = room.get("_touchTick", 0) + 1
    room["_touchTick"] = tick
    log = room.setdefault("_touchLog", [])
    # 顺便清掉历史重复项（老版本只 append，同一 seq 可能已堆了好几条）
    log[:] = [e for e in log if e.get("seq") != seq]
    log.append({"seq": seq, "tick": tick})


def draw_view(r, code, token, since, data=None):
    """房间视图：thinking of it as "render what this token may see".
    strokes 增量、feed、选词候选（只给画师）、命中数。"""
    # 整份视图按「这个 token 能看什么」渲染：word / candidates / art 都是有条件下发
    pres = PRESENCE.setdefault(code, {})
    if token:
        # 轮询即心跳：只写内存 PRESENCE，不进 state.json（每 1.5 秒写盘太贵）
        beat(pres, code, token)
    prune_members(pres)
    members = pres.get("members", {})
    # 座位凭证 vs 观战者：token 不在 players 里就是观战（me=None，视图里不会出现 you）
    me = find_player(r, token) if token else None
    pi = r["painterIdx"] % len(r["players"]) if r["players"] else None
    is_painter = bool(me and pi is not None and r["players"][pi]["token"] == token)
    over_round = r["phase"] == "reveal"
    strokes = r.get("strokes", [])
    hits = r.get("hits", [])
    # D-01：正在画的一笔会用同一个 seq 反复覆盖。对 since 已经越过它的观众，
    # 增量切片里天然没有它，只能把「刚改动过的几笔」补回去（客户端按 seq-1 覆盖本地）。
    # 按 tick 记账：只回发「该 token 上次拉取之后」被改写的 seq；同一 seq 多笔只补最终态。
    tick = r.get("_touchTick", 0)
    touch_log = r.get("_touchLog") or []
    seen = (r.get("_touchSeen") or {}).get(token) if token else None
    if seen is None:
        seen = tick        # 新观众不回放历史改写，增量切片已够
    last_touch = {}
    for e in touch_log:
        s = e.get("seq")
        if e.get("tick", 0) <= seen:
            continue
        if isinstance(s, int) and 1 <= s <= len(strokes) and s <= since:
            last_touch[s] = True
    touches = list(last_touch)
    # 答案下发边界只有三种：本人是画师 / 已进 reveal / 房间已结束；其余一律 None
    st = {"code": r["code"], "status": r["status"], "phase": r["phase"], "round": r["round"],
          "host": token == r["host"],
          "totalRounds": r.get("totalRounds"),
          "players": [{"name": p["name"], "av": avatar_of(data, p.get("pass")), "pid": p.get("pass") or None,
                       "np": nameplate_of(data, p.get("pass")), "h": honor_of(data, p.get("pass")),
                       "here": p["token"] in members,
                       "left": bool(p.get("left")), "score": p.get("score", 0)} for p in r["players"]],
          "painterName": r["players"][pi]["name"] if pi is not None else "",
          "roundEndsAt": int(r["roundEndsAt"] * 1000) if r.get("roundEndsAt") and r["phase"] == "draw" else None,
          "pickingEndsAt": int(r["pickingEndsAt"] * 1000) if r.get("pickingEndsAt") and r["phase"] == "picking" else None,
          "revealEndsAt": int(r["revealEndsAt"] * 1000) if r.get("revealEndsAt") and r["phase"] == "reveal" else None,
          "serverNow": int(time.time() * 1000),
          # feed 只发尾部 30 条；时间戳一律毫秒，前端用 serverNow 校正本机时钟
          "feed": r.get("feed", [])[-30:],
          "log": r["log"][-6:],
          "word": r.get("word") if (is_painter or over_round or r["status"] != "playing") else None,
          "correctName": r.get("correctName"),
          "hitCount": len(hits),
          # wordLen 只报字数（画师除外都要靠它猜），draw 以外阶段为 None
          "wordLen": (len(r.get("word") or "") if r["phase"] == "draw" else None),
          "react": _react_view(r, token),
          # 作品快照只在 reveal / 已结束下发，别提前把画师的画漏给正在猜的人
          "art": (r.get("art") or {}).get(str(r["round"])) if (r["phase"] == "reveal" or r["status"] != "playing") else None,
          # 增量：since = 客户端已有的条数；注意被原地覆盖的旧 seq（<= since）不会重发
          # （D-01：把刚覆盖过的那几笔额外补回，见上方 touches）
          "strokes": (strokes[since:] if since <= len(strokes) else [])
                     + [strokes[s - 1] for s in touches],
          "strokesLen": len(strokes),
          "clearSeq": r.get("clearSeq", 0)}
    if is_painter and r["phase"] == "picking":
        # 候选只给画师、只在选词阶段——「谁能看到词」的边界之一
        st["candidates"] = r.get("candidates") or []
    if r["phase"] == "over":
        st["standings"] = r.get("standings") or []
    if me:
        st["you"] = {"name": me["name"], "isPainter": is_painter,
                     "done": any(h["token"] == token for h in hits)}
    if over_round:
        # myGain 只在 reveal 取得到：_gains 每轮开始就清空，过时就没了
        st["myGain"] = (r.get("_gains") or {}).get(token, 0)
        st["myHardship"] = bool((r.get("_hardship") or {}).get(token))
    # 记录本 token 已看过当前 tick；只清理「所有在座观众都看过」的改动条目。
    # 还没来拉过的座位默认 seen=0 → floor=0，条目全部保留，所以本间隔内连发多少笔都不会丢；
    # 拉过之后再改，只会补回改过的那几笔，旧 seq 不会跨轮重复下发。
    if token:
        seen_map = r.setdefault("_touchSeen", {})
        seen_map[token] = tick
        alive = {p["token"] for p in r["players"] if not p.get("left")}
        for k in list(seen_map):
            if k not in alive and k != token:
                del seen_map[k]
        # 未拉过的在座观众按 0 计：所有座位都看过之后 floor 才前移，谁也不会漏笔
        floor = min([seen_map.get(t, 0) for t in alive] or [tick])
        r["_touchLog"] = [e for e in touch_log
                          if e.get("tick", 0) > floor and 1 <= e.get("seq", 0) <= len(strokes)]
    return st


# ---------- 路由（I-04 批次 B 自 app.py 原样迁入） ----------
import uuid
from gq.auth import pass_id
from gq.registry import register
from gq.rooms import MAX_NAME, alloc_code, clean_game_rooms, ensure_host, game_rooms, heartbeat_stale, live_shared_room, resume_player, settle_shared_room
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
        # 先回收过期房再抽号，否则僵尸房会吃掉 4 位房号空间
        clean_game_rooms(rooms, "draw")
        code = alloc_code(data)
        if not code:
            h._json({"error": "房间号抽不出来了，再试一次"}, 400)
            return
        # token 是座位凭证（不是通行证）：换了 token 就算新人；host/画师/猜中记录都按 token 记
        token = uuid.uuid4().hex
        pid0 = pass_id(payload)
        if pid0:
            pass_record(data, pid0)["name"] = name
        # 建房即入 lobby：phase=None、全员 0 分；totalRounds 要等房主开局时才按在场人数定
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
    # 分支顺序不能重排：旧 token 续座 → 同通行证认领 → 局中补位 / 满员观战 → 新座
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "draw", code)
        if room is None:
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        me = find_player(room, tok) if tok else None
        if me:
            now = time.time()
            # 宽限内回来 = 撤销 left；对局中 force 接管原座时不受宽限限制
            if not is_gone(me, now):
                if resume_player(me, room, now):
                    room["activity"] = now
                    save_state(data)
                h._json({"room": code, "token": tok, "state": draw_view(room, code, tok, 0, data=data)})
                return
            if room["status"] == "lobby":
                room["players"] = [p for p in room["players"] if p is not me]
                ensure_host(room, code)   # S-01 同根因：删人后房主键不能悬空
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
                ensure_host(room, code)   # 清旧位后房主键一并收敛
                save_state(data)
            else:
                h._json({"room": code, "token": _same["token"],
                            "state": draw_view(room, code, _same["token"], 0, data=data)})
                return
        if room["status"] != "lobby" or len(room["players"]) >= DRAW_PLAYER_MAX:
            # 8 = 座位上限；满了（且对局中）只能纯观战：返回 spectator、无 token，也就看不到 word
            if len(room["players"]) < DRAW_PLAYER_MAX:
                # L-01：对局中进房也发 token 入座（队尾追加，painterIdx 绝对索引取模，
                # 不打乱当前轮；新座位从下一轮起参与轮转）——之前纯观战无 token，
                # 半路进房的人永远上不了桌
                # 追加即「只增不删」：对局中 players 下标稳定，draw_next_painter 的取模才有意义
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
        ensure_host(room, code)   # 新座接管删空后的房主键（S-01 同根因）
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
        # 三种 kind：add（带 seq 的增量）/ undo（弹最后一笔）/ clear（清板并 +1 clearSeq）
        if kind == "undo":
            if room["strokes"]:
                room["strokes"].pop()
            room["strokeTouch"] = None
            room["strokeTouches"] = []
            room["_touchLog"] = []      # 板面重置：改写记录一并作废，避免跨轮重复下发
            room["_touchSeen"] = {}
        elif kind == "clear":
            room["strokes"] = []
            room["strokeTouch"] = None
            room["strokeTouches"] = []
            room["_touchLog"] = []      # 板面重置：改写记录一并作废，避免跨轮重复下发
            room["_touchSeen"] = {}
            room["clearSeq"] += 1
        else:
            # 形状/范围全部服务端复核：坐标 0..2000（前端按 1000 宽缩放后回报）、
            # 一笔 ≤600 点、线宽 1..24、颜色截 9 字符（#RRGGBB / #RRGGBBAA）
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
            # seq = len+1 是追加；1..len 是原地覆盖（重发/纠错）；跳跃的 seq 被静默忽略，
            # 回包只给 len —— 客户端拿 len 校正本地计数器，服务端条数才是权威
            # 注意：覆盖旧 seq 不会把变化推给「since 已经越过该条」的客户端
            if seq == len(room["strokes"]) + 1:
                # 400 笔上限是 state.json 体积护栏，撞上了要用户先 clear
                if len(room["strokes"]) >= 400:
                    h._json({"error": "画不下了，清一下再画"}, 400)
                    return
                room["strokes"].append({"seq": seq, "points": points, "c": color, "w": w})
                _mark_touch(room, seq)
            elif 1 <= seq <= len(room["strokes"]):
                room["strokes"][seq - 1] = {"seq": seq, "points": points, "c": color, "w": w}
                _mark_touch(room, seq)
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
        # P5（批 3）：离场者不许再答题记分——与卧底 describe/vote 的 403 口径对齐
        if is_gone(me):
            h._json({"error": "你已经离开这局了"}, 403)
            return
        painter = room["players"][room["painterIdx"] % len(room["players"])] if room["players"] else None
        if room["status"] != "playing" or room["phase"] != "draw":
            h._json({"error": "这一轮已经结束了"}, 400)
            return
        if painter and painter["token"] == token:
            h._json({"error": "画画的人不能猜"}, 403)
            return
        if any(h["token"] == token for h in room.get("hits", [])):
            # 猜对过就不能再刷分；生成器变量 h 在这里遮蔽了 HTTP handler，仅作用域内，不影响回包
            h._json({"error": "你已经猜对了，等下一轮"}, 400)
            return
        # 30 字截断；判等去空格 + 转小写（英文大小写不敏感，中文无影响）
        text = str(payload.get("text", "")).strip()[:30]
        if not text:
            h._json({"error": "先写个答案"}, 400)
            return
        feed = room.setdefault("feed", [])
        if text.replace(" ", "").lower() == str(room.get("word", "")).replace(" ", "").lower():
            # 猜对：记名次分，本轮继续；答案只藏在服务端，feed 不剧透
            draw_on_guess(room, data, me)
        else:
            # 错误答案照常广播（同样封顶 40 条）；正确词绝不进 feed——feed 是全房共享的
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
        # 解析失败按 0 = 全量重发：宁可多画一遍，也别让客户端少一截
        since = 0
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "draw", code)
        if room is None:
            # 房间被回收时顺手清 PRESENCE：房号可能马上被别的游戏复用
            PRESENCE.pop(code, None)
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        me = find_player(room, token) if token else None
        now = time.time()
        # 一次轮询里四件事有固定先后：结算到期离场 → 复活本人 → 惰性推进 phase → 出视图
        settled = settle_shared_room(data, "draw", room, code, now)
        resumed = bool(me and resume_player(me, room, now))
        before = room["phase"]
        ticked = draw_tick(room, data, now)
        # P1（批 3）：必须先把视图算出来再落盘——draw_view 末尾会写 _touchSeen 并裁剪
        # _touchLog，原来 save_state 在它之前，记账随请求结束一起丢弃：客户端 since
        # 越过被改写的那一笔后，永远收不到补笔终态。现在把这两处内存变化也纳入保存条件。
        seen_before = dict(room.get("_touchSeen") or {})
        log_before = list(room.get("_touchLog") or [])
        st = draw_view(room, code, token, since, data=data)
        touched = ((room.get("_touchSeen") or {}) != seen_before
                   or (room.get("_touchLog") or []) != log_before)
        # 只有真变了才落盘：state 每 1.5 秒轮询一次，不能每次都写 state.json
        if room["phase"] != before or ticked or resumed or settled or touched:
            save_state(data)
        h._json({"state": st})
    return


def draw_start_next(h, payload):
    """start/next 共用：开局/下一轮（I-04 批次 B 自 app.py 原样迁入）"""
    # 同一个函数服务 /api/draw/start 与 /api/draw/next，靠 path 区分分支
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
            # start 允许 lobby 或 phase=over（再来一局）；next 分支只允许 reveal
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
            # -1 让 draw_next_painter 从 0 号算起：第一位画师就是 players[0]
            room["painterIdx"] = -1
            room["status"] = "playing"
            draw_setup_game(room)
        elif room["phase"] != "reveal":
            h._json({"error": "这轮还没结束"}, 400)
            return
        # 注意：下面这段推进逻辑是 draw_advance 的手抄版（房主手点「下一轮」抢先推进），
        # 改轮转/收官规则时要两处同步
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
    # F-01：dataURL 会原样落进房间、再由前端拼进 <img src="...">，必须只收干净的
    # base64 图像——白名单只放行明确栅格格式；`data:image/svg+xml` 能内嵌脚本，一律拒绝。
    # 引号/尖括号/空白都可能闭合属性注入脚本（前端已加 esc，这里再兜一层）。
    allowed = ("data:image/png;base64,", "data:image/jpeg;base64,",
               "data:image/gif;base64,", "data:image/webp;base64,")
    if (not img.startswith(allowed) or len(img) > 400_000
            or any(ch in img for ch in '"\'<>\n\r\t ')):
        # 40 万字符上限：art 会跟着房间落进 state.json，不能无上限收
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
            # 只在揭晓窗口收：作画中就传等于把画提前漏给正在猜的人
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
    """按累计猜对次数分档：阈值从高到低取第一个满足的段位名（0 次也有名字）。"""
    for th, name in DRAW_TIERS:
        if guesses >= th:
            return name
    return "看个热闹"

# room_game=True 让房号分配 / 大厅 / room/leave 认得 draw；state_fn 是自定义的
# （带惰性 tick 与 settle），所以不走 view+tick 的通用形态
register("draw", tier_fn=draw_tier, routes=_routes, state_fn=draw_state, room_game=True, max_players=DRAW_PLAYER_MAX)
