# -*- coding: utf-8 -*-
"""gq.games.memory -- 记忆三件共享引擎（chimp 数字翻牌记忆（原型黑猩猩测试）/ num 验证码记忆 / seq 顺序记忆）

防伪等级 = 硬：谜面由服务端生成（token 持有），关末/错题由服务端对答案判卷，
分数按"实际过关数"结算，前端伪造不了名次。谜面内容本身会下发到玩家屏幕
（这是玩法 inherent 的，和 humanbenchmark 一样），服务端权威的是"判卷与记账"。

流程（每局）：
  POST /api/{g}/start  → {token, level, lives, view}     view = 谜面（格子/数字/灯序）
  POST /api/{g}/clear  {token, answer} → 对答案：
        对 → {ok:true,  level+1, 新 view}
        错 → {ok:false, lives-1}；命尽 → {over:true, 结算}
  POST /api/{g}/end    {token} → 主动收工结算
结算：grant_solo 共享日预算分档给分、st_max 记生涯 best、check_ach、log_play。
"""
import random
import time
import uuid

from gq.auth import pass_id
from gq.playlog import log_play
from gq.points import (add_report, check_ach, grant_solo, pass_display,
                       pass_record, st_max)
from gq.store import LOCK, load_state, save_state

TTL = 600.0          # 会话 10 分钟无动静作废
MIN_SEC_PER = 0.25   # 每关最少耗时（秒/题）：脚本瞬时清关直接拒，不扣命
MIN_SEC_CHIMP = 0.15 # chimp 是纯点击,人类 4 连点 0.6-0.9s 属正常,阈值单独放宽到 0.15s/题
                     # （0.25 对 chimp 低关=玩得越好越被误判「不科学」;num/seq 要打字/记忆,维持 0.25）
SESSIONS = {}        # token -> 局内状态（内存，重启即清，无所谓）
                     # 不落盘的理由：局内只有「谜面 + 当前关数」这种可丢的进度，真正的账
                     # （pts / best / 战报）只在 _finalize 里一次性写进 state.json。
                     # 进程重启丢的是「打到第 7 关没结算」的那一局，不会留下半局脏账。

CHIMP_COLS, CHIMP_ROWS = 7, 9   # 63 格，跟 humanbenchmark 克隆站一致

# 段位（按生涯最高过关数，越大越好）
TIERS = {
    "chimp": ((12, "黑猩猩本猩"), (10, "过目不忘"), (8, "眼疾手快"), (6, "普通人"), (0, "刚进化")),
    "num":   ((12, "人肉密码库"), (10, "电话簿成精"), (8, "数字超频"), (6, "普通人"), (0, "刚学会数数")),
    "seq":   ((12, "灯神本神"), (10, "十步成诗"), (8, "节奏大师"), (6, "普通人"), (0, "还在找规律")),
}
# 计分档（按本局最高过关数）：门槛 → 分数，进 grant_solo 共享日预算
PTS = {
    "chimp": ((10, 12), (8, 8), (6, 5), (0, 2)),
    "num":   ((9, 12), (7, 8), (5, 5), (0, 2)),
    "seq":   ((10, 12), (8, 8), (6, 5), (0, 2)),
}
# 起手难度：chimp 4 个 / num 4 位 / seq 1 步——都是「第一次玩就能过」的门槛，
# 也是 _finalize 判「一关没过」的基准（best 初始为 START-1）
START = {"chimp": 4, "num": 4, "seq": 1}
BEST = {"chimp": "chimp_best", "num": "num_best", "seq": "seq_best"}
TITLES = {"chimp": "数字翻牌记忆", "num": "验证码记忆", "seq": "顺序记忆"}
UNIT = {"chimp": "个", "num": "位", "seq": "步"}
# 只有打到高分档才进战报 feed，别让日常刷分刷屏
REPORT_MIN = {"chimp": 10, "num": 9, "seq": 10}


def tier(game, level):
    """按本局最高过关数出段位名（越大越好）；表按阈值降序，取第一个满足 level >= 阈值的档。"""
    for th, name in TIERS[game]:
        if level >= th:
            return name
    return TIERS[game][-1][1]


def points_for(game, level):
    """本局最高过关数 → 计分档名义分（12/8/5/2）。

    返回的是名义值：真正到账还要过 grant_solo → curve_award 的收益曲线，会被衰减。
    """
    for th, pts in PTS[game]:
        if level >= th:
            return pts
    return 2


def _gen(game, level):
    """返回 (下发给前端的谜面 view, 服务端留存的答案)。"""
    # view 与 answer 一次生成、分两路走：answer 只留在 SESSIONS 里，防伪全靠这个分离——
    # 任何「把答案塞进 view 一起下发」的改动都等于删掉本模块的防伪
    if game == "chimp":
        cells = random.sample(range(CHIMP_COLS * CHIMP_ROWS), level)
        view = {"cols": CHIMP_COLS, "rows": CHIMP_ROWS,
                "cells": [{"i": c, "n": k + 1} for k, c in enumerate(cells)]}
        return view, list(cells)
    if game == "num":
        digits = "".join(random.choice("0123456789") for _ in range(level))
        return {"digits": digits}, digits
    pads, prev = [], -1
    for _ in range(level):
        p = random.randrange(9)
        while p == prev:      # 不连闪同一盏，玩起来更清楚
            p = random.randrange(9)
        pads.append(p)
        prev = p
    return {"pads": pads}, pads


def _check(game, s, ans):
    """服务端判卷：num 比字符串（去首尾空白），chimp/seq 比整数列表，长度不符直接 False。

    逐个拒 bool 是必须的——`True == 1`，不拦的话前端传 [true,true,...] 能骗过相等比较。
    """
    if game == "num":
        return str(ans).strip() == s["answer"]
    if not isinstance(ans, list):
        return False
    vals = []
    for a in ans:
        if isinstance(a, bool) or not isinstance(a, int):
            return False
        vals.append(a)
    return vals == s["answer"]


def _sweep():
    """惰性清理过期会话：只在 start 里调，没有后台线程。

    注意它只按 `last` 判 TTL，而 `last` 只有 clear 会刷新——所以「过期」实际是
    「下次有人开局时才作废」；中间照样能继续答，宁可多给玩家一次机会也不误伤长考。
    """
    now = time.time()
    for k in [k for k, v in SESSIONS.items() if now - v["last"] > TTL]:
        del SESSIONS[k]


def start(handler, game, payload):
    """开一局：发 token、按起手难度生成第一道谜面，命固定 3 条。

    会话只存在 SESSIONS 里；同一个通行证可以同时开多局（各 token 独立），互不影响。
    """
    pid = pass_id(payload)
    _sweep()
    token = uuid.uuid4().hex
    view, answer = _gen(game, START[game])
    SESSIONS[token] = {"game": game, "pid": pid, "level": START[game], "lives": 3,
                       "best": START[game] - 1, "answer": answer,
                       "lv_start": time.time(), "last": time.time()}
    handler._json({"token": token, "level": START[game], "lives": 3, "view": view})


def clear(handler, game, payload):
    """交答案并推进一关：对 → 升一级出新题；错 → 扣命，命尽即结算；太快 → 400 且不扣命。

    返回里带 `truth` 的只有「答错但还有命」这一支：本题已作废、答案已重掷，回传只作教学用。
    """
    token = str(payload.get("token", ""))
    s = SESSIONS.get(token)
    if not s or s["game"] != game:
        handler._json({"error": "这一局已经过期，重新开始一局吧"}, 400)
        return
    s["last"] = time.time()
    # 合理性：这一关至少要花 0.25（chimp 0.15）秒/题（脚本瞬时清关直接拒，不扣命）
    # 阈值按关数线性放大（min_sec * level），越到高关给的时间越多；拒掉时不刷新 lv_start，
    # 玩家隔一会儿重提交仍然算数，所以误伤可以自愈
    min_sec = MIN_SEC_CHIMP if game == "chimp" else MIN_SEC_PER
    if time.time() - s["lv_start"] < min_sec * s["level"]:
        handler._json({"error": "这么快不科学，重新看一遍题"}, 400)
        return
    if _check(game, s, payload.get("answer")):
        s["best"] = max(s["best"], s["level"])
        s["level"] += 1
        view, s["answer"] = _gen(game, s["level"])
        s["lv_start"] = time.time()
        handler._json({"ok": True, "level": s["level"], "lives": s["lives"], "view": view})
        return
    s["lives"] -= 1
    if s["lives"] <= 0:
        # P1：先原子摘除会话再结算。dict.pop 在 GIL 下是原子的，并发重复提交也只有一个
        # 线程能摘到；其余（以及之后任何 /clear、/end）一律走「这一局已经过期」。
        # 原来没摘除，自然结算后还能再交一次再结算，前端 soloAbandon 的 /end 又补一刀。
        if SESSIONS.pop(token, None) is None:
            handler._json({"error": "这一局已经过期，重新开始一局吧"}, 400)
            return
        result = _finalize(s)
        handler._json({"ok": False, "over": True, "level": result["level"],
                       "gain": result["gain"], "pts": result["pts"],
                       "tier": tier(game, result["level"])})
        return
    # 先把旧答案存下来：下面 _gen 会把 s["answer"] 覆盖成新题的答案
    truth = s["answer"]
    view, s["answer"] = _gen(game, s["level"])   # 同一难度换一题再试
    s["lv_start"] = time.time()
    handler._json({"ok": False, "over": False, "lives": s["lives"],
                   "level": s["level"], "view": view, "truth": truth})


def end(handler, game, payload):
    """主动收工：pop 掉会话再结算，所以同一个 token 只能结算一次（重复调用直接 400）。"""
    token = str(payload.get("token", ""))
    s = SESSIONS.pop(token, None)
    if not s or s["game"] != game:
        handler._json({"error": "这一局已经过期，重新开始一局吧"}, 400)
        return
    result = _finalize(s)
    handler._json({"over": True, "level": result["level"], "gain": result["gain"],
                   "pts": result["pts"], "tier": tier(game, result["level"])})


def _finalize(s):
    """结算一局：写生涯 best、按档发分、够门槛发战报、跑成就，全程持 LOCK。

    返回 {level, gain, pts}；gain 是**实际到账**（可能小于名义分，甚至 0 —— 曲线衰减到顶
    或者一关没过都会是 0），前端要按 gain 显示而不是按 PTS 表算。
    """
    game = s["game"]
    # 用 best 而不是 s["level"]：level 是「当前待闯的关」= 已过关数 + 1，直接结算会多算一关
    level = s["best"]
    pid = s["pid"]
    gain, pts_total = 0, None
    flag = {}
    with LOCK:
        data = load_state()
        name = pass_display(data, pid) if pid else None
        if pid:
            rec = pass_record(data, pid)
            st_max(rec, BEST[game], level)
            # 一关没过（best 仍 = 起手值-1）不发分：堵「start→立刻 end」每轮稳拿 2 分的循环
            if level < START[game]:
                log_play(game, pid, name, "level%d" % level, level)
                return {"level": level, "gain": 0, "pts": rec.get("pts", 0)}
            # 上面那次 return 没有 save_state：st_max 对内存副本的写入一并丢弃，正合本意
            gain = grant_solo(data, pid, points_for(game, level), out=flag)
            # 战报门槛与 PTS 的最高档同值：只有打到该游戏的顶档才上 feed，日常刷分不刷屏；
            # gain=0 时也不上，免得出现「上了战报其实一分没得」
            if gain and level >= REPORT_MIN[game]:
                add_report(data, "{} {}记到 {}{}".format(
                    name, TITLES[game], level, UNIT[game]), pid)
            check_ach(data, pid, rec)
            pts_total = rec.get("pts", 0)
            save_state(data)
    # 打点刻意放在 LOCK 外：log_play 自带 SQLite 锁且失败静默，没必要占着全局锁做磁盘 IO
    log_play(game, pid, name, "level%d" % level, level)
    return {"level": level, "gain": gain, "hardship": bool(flag.get("hardship")),
            "pts": pts_total}
