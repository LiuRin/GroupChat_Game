# -*- coding: utf-8 -*-
"""gq.games.rogue -- 「肉鸽牌局」服务端编排（P2，ROGUE-PLAN §3 P2 / §5 契约）

纯函数引擎在 gq.games.rogue_core（P1-1 交付，零 I/O 零路由）；本文件只做
HTTP 编排：会话存取、参数校验、回包形状、终局结算。**不改引擎**。

会话存 data["rogue"]["sessions"]（token → session），session 是 rogue_core
形状（docstring 见 rogue_core 头）+ 四个编排层字段：
  pid        str   通行证 id（开局人；结算发分对象）
  activity   float 最后活动 ts（TTL 回收）
  earned     int   本局累计名义积分（每过一关 +5 / 无尽每层 +10 / 通关三章 +25）
  settled    bool  终局结算已做过（幂等护栏；重启后靠 state.json 里的标记续存）

路由（注册表分发，app.py 仅 REG_ONLY_POSTS 加一行门禁）：
  POST /api/rogue/new            → {token, state}          匿名 403 needRegister（app.py 门禁）
  POST /api/rogue/play           → {score, handType, breakdown, state, blindCleared?, over?, gain?}
  POST /api/rogue/discard        → {state}
  POST /api/rogue/shop           → {state, shop?, gain?}   action: buy|upgrade|reroll|cashout
  GET  /api/rogue/state?token=   → {state, shop?}          断线恢复；rogue 无轮询，进视图拉一次

回包 state 按 ROGUE-PLAN 附录 B.1 读集下发（紧凑、**不带 deck/seed**——牌堆
顺序是服务端权威判定的一切，泄露即作弊）：token/phase/ante/endless/blindNo/
blindName/blindReq/roundScore/money/hands/discards/hand/jokers(展开牌面)/
handLevels(9 型)/deckLeft/depth。shop 对象 = rogue_core.shop_view（cashout
服务端算好一个数，UI 不复算）。

gain 口径（附录 B.7.3 可选字段，toastGrant 用）：
  play blindCleared → gain = 5 / 无尽 10（本关名义入账，与终局一次性结算分开记）
  shop cashout（ante3 Boss 清 → 进无尽层那一刻）→ gain = 25（通关三章一次性）
  play over（终局）→ gain = grant_solo 实际到账（过曲线 + R2 系数后的真数）

结算（§0 积分口径拍板）：**终局一次性 grant_solo**（名义 = earned 累计，走
单人曲线与 R2 系数）+ st_max rogue_best_depth + check_ach + add_report（终局
一条）+ log_play（终局一条，score=depth）。中途弃局不结算——会话靠 TTL 3h
自然回收（与 gomokuai 同口径），未入账的 earned 随会话消失，这是有意的：
rogue 局可断线恢复（B.7.1），没有「离开即结算」的锚点。
"""
import hashlib
import json
import os
import time
import uuid
from urllib.parse import parse_qs, urlparse

from gq.auth import SECRET, pass_id
from gq.playlog import log_play
from gq.points import (add_report, check_ach, grant_solo, pass_display,
                       pass_record, st_max)
from gq.registry import register
from gq.store import LOCK, ROOT, load_state, registered_pass, save_state
from gq.games import rogue_core

ROGUE_TTL = 3 * 3600     # 会话回收（照 gomokuai：turn-based 可续局）
MAX_SESSIONS = 64        # 单人局没有房号竞争，纯防内存堆积（gomokuai 同款）

BLIND_NAMES = ("小盲注", "大盲注", "Boss 盲注")
# 积分口径（ROGUE-PLAN §0 冻结，2026-11-13 用户选默认档；数值是拍板常量）
PTS_PER_BLIND = 5        # 每过一关
PTS_CLEAR_CH3 = 25       # 通关三章一次性
PTS_ENDLESS_BLIND = 10   # 无尽层每层


def _load_jcfg():
    """读 data/rogue_jokers.json（{meta, jokers:[...]}）→ {id: def}。
    import 期读一次（改词库须重启，同 store 的 data 缓存惯例）；坏文件回落空表，
    引擎 jcfg.get 全部兜底，游戏可开只是商店空转。"""
    path = os.path.join(ROOT, "data", "rogue_jokers.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw["jokers"] if isinstance(raw, dict) and "jokers" in raw else raw
        return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}
    except (ValueError, OSError, KeyError):
        return {}


_JCFG = _load_jcfg()


def _seed():
    """本局主种子：blake2b(SECRET + uuid) 派生 int——玩家不可预测（§0 防伪架构：
    牌堆 seed 在服务端，SECRET 掺过，前端纯渲染）。"""
    h = hashlib.blake2b((SECRET + uuid.uuid4().hex).encode("utf-8"), digest_size=16)
    return int(h.hexdigest(), 16)


def _sessions(data):
    """取（必要时建）data["rogue"]["sessions"]，返回活引用。调用方必须持 LOCK。"""
    store = data.setdefault("rogue", {})
    if not isinstance(store, dict):
        store = data["rogue"] = {}
    sessions = store.setdefault("sessions", {})
    if not isinstance(sessions, dict):
        sessions = store["sessions"] = {}
    return sessions


def _sweep(sessions):
    """惰性回收过期会话（只在 new/state 里扫）。未结算的局随会话消失不补结算
    （本模块头注释「中途弃局不结算」口径）；这里只删，不写盘（写盘由调用方做）。"""
    now = time.time()
    for k in [k for k, s in sessions.items() if now - s.get("activity", 0) > ROGUE_TTL]:
        del sessions[k]


# ---------- 回包展开（附录 B.1 读集；服务端权威字段不出门） ----------

def public_state(s):
    """session → B.1 冻结读集。jokers 会话内是 [{uid,id,g}]，展开成
    {uid,id,sticker,name,desc,g?}（g 有非零项才带：growth 现值，UI 可显示）。"""
    js = []
    for jk in s["jokers"]:
        jd = _JCFG.get(jk["id"], {})
        out = {"uid": jk["uid"], "id": jk["id"],
               "sticker": jd.get("sticker", ""),
               "name": jd.get("name", jk["id"]),
               "desc": jd.get("desc", "")}
        g = jk.get("g") or []
        if any(x for x in g):
            out["g"] = [int(x) for x in g]
        js.append(out)
    return {
        "token": s["token"],
        "phase": s["phase"],
        "ante": s["ante"],
        "endless": bool(s["endless"]),
        "blindNo": s["blindNo"],
        "blindName": BLIND_NAMES[s["blindNo"]] if 0 <= s["blindNo"] < len(BLIND_NAMES) else "",
        "blindReq": s["blindReq"],
        "roundScore": s["roundScore"],
        "money": s["money"],
        "hands": s["hands"],
        "discards": s["discards"],
        "hand": [dict(c) for c in s["hand"]],
        "jokers": js,
        "handLevels": {t: dict(lv) for t, lv in s["handLevels"].items()},
        "deckLeft": len(s["deck"]),
        "depth": s["depth"],
    }


def _shop_obj(s):
    """商店对象（B.1 冻结形状，cashout 服务端算好）；非商店阶段 None。"""
    return rogue_core.shop_view(s, _JCFG)


# ---------- 终局结算（LOCK 内调用；settled 幂等） ----------

def _settle_over(data, s):
    """手牌耗尽终局：一次性结算。返回 grant_solo 实际到账（回包 gain 用）。
    匿名（理论上被门禁挡住，防御式兜底）记 log 不发分。"""
    if s.get("settled"):
        return 0
    s["settled"] = True
    pid = s.get("pid")
    name = pass_display(data, pid) if pid else None
    depth = int(s.get("depth", 1))
    gain = 0
    if pid and registered_pass(data, pid):
        rec = pass_record(data, pid)
        gain = grant_solo(data, pid, int(s.get("earned", 0)))
        st_max(rec, "rogue_best_depth", depth)
        check_ach(data, pid, rec)          # rg_ 成就 P4-4 未定，先挂全量评估位
        # 战报包 try/except（7aa6585 教训）：播报出错不许连累结算
        try:
            add_report(data, "{} 肉鸽牌局终局，最深打到第 {} 层".format(name, depth), pid)
        except Exception:
            pass
    log_play("rogue", pid, name, "over", depth,
             extra={"ante": s.get("ante", 1), "endless": bool(s.get("endless")),
                    "depth": depth, "earned": int(s.get("earned", 0)),
                    "clear3": bool(s.get("endless"))})
    return gain


# ---------- 路由 ----------

def rogue_new(h, payload):
    """开新局。匿名 403 needRegister 由 app.py REG_ONLY_POSTS 门禁统一拒（R1 唯一口径）。"""
    pid = pass_id(payload)
    token = uuid.uuid4().hex
    with LOCK:
        data = load_state()
        sessions = _sessions(data)
        _sweep(sessions)
        while len(sessions) >= MAX_SESSIONS:      # 淘汰最久没动的（gomokuai 同款）
            oldest = min(sessions, key=lambda k: sessions[k].get("activity", 0))
            del sessions[oldest]
        s = rogue_core.new_session(_seed(), token=token, jcfg=_JCFG)
        s["pid"] = pid
        s["activity"] = time.time()
        s["earned"] = 0
        s["settled"] = False
        sessions[token] = s
        save_state(data)
    h._json({"token": token, "state": public_state(s)})
    return


def rogue_play(h, payload):
    """打一手（1–5 张，手牌下标 0 起）。服务端权威结算；过关/终局在此结算 gain。"""
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        try:
            res = rogue_core.play_hand(s, _JCFG, payload.get("cards"))
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        out = {"score": res["score"], "handType": res["handType"],
               "breakdown": res["breakdown"], "state": public_state(s)}
        if res["blindCleared"]:
            # 本关名义入账（§0：每过一关 +5 / 无尽每层 +10）；真发分在终局一次性做
            pts = PTS_ENDLESS_BLIND if s["endless"] else PTS_PER_BLIND
            s["earned"] = s.get("earned", 0) + pts
            out["blindCleared"] = True
            out["gain"] = pts
        if res["over"]:
            out["over"] = True
            out["gain"] = _settle_over(data, s)   # 终局：实际到账覆盖 gain
        save_state(data)
    h._json(out)
    return


def rogue_discard(h, payload):
    """弃一次牌（1–5 张，消耗 1 次弃牌机会）。回包只有 state（无 breakdown）。"""
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        try:
            rogue_core.discard_cards(s, _JCFG, payload.get("cards"))
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        save_state(data)
        h._json({"state": public_state(s)})
    return


def rogue_shop(h, payload):
    """商店动作 buy|upgrade|reroll|cashout。cashout 兼任「离店 → 下一关 /
    进无尽层」（B.7.4）：引擎里已推进盲注，这里只负责通关三章 +25 的记账与 gain。"""
    token = str(payload.get("token", ""))
    action = str(payload.get("action", ""))
    arg = payload.get("arg")
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        was_endless = bool(s["endless"])          # cashout 前的章号，判通关三章用
        was_ante = int(s["ante"])
        try:
            rogue_core.shop_action(s, _JCFG, action, arg)
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        out = {"state": public_state(s)}
        if s["phase"] == "shop":                  # 离店动作（cashout）后 phase=blind，不带 shop
            out["shop"] = _shop_obj(s)
        if action == "cashout" and not was_endless and was_ante >= 3 and s["endless"]:
            # 通关三章一次性 +25（§0）：cashout 把 ante3 Boss 兑成 ante4 无尽层的这一次
            s["earned"] = s.get("earned", 0) + PTS_CLEAR_CH3
            out["gain"] = PTS_CLEAR_CH3
        save_state(data)
    h._json(out)
    return


def rogue_state(h):
    """断线恢复（B.3.5）：进视图一次性 GET，按 phase 分支整卡重建；rogue 无轮询。"""
    qs = parse_qs(urlparse(h.path).query)
    token = qs.get("token", [""])[0]
    with LOCK:
        data = load_state()
        sessions = _sessions(data)
        _sweep(sessions)
        s = sessions.get(token)
        if s is None:
            h._json({"error": "这一局不存在，或已经过期"}, 404)
            return
        s["activity"] = time.time()
        save_state(data)
        out = {"state": public_state(s)}
        if s["phase"] == "shop":
            out["shop"] = _shop_obj(s)
    h._json(out)
    return


_routes = {"new": rogue_new, "play": rogue_play, "discard": rogue_discard,
           "shop": rogue_shop}

register("rogue", routes=_routes, state_fn=rogue_state)
# 不是 room_game（单人局，无房号/大厅概念，gomokuai 同款不进 ROOM_GAMES）
