# -*- coding: utf-8 -*-
"""gq.games -- P2 单人游戏 + 多人游戏模块包。

每个游戏一个模块，对外暴露处理函数/纯函数，app.py 的 if 链里一行转发。
规格与防伪等级见 docs/ROADMAP.md「2026-11-05 晚批」。
"""
import time

# 在线心跳（原 app.py 原样搬出）：轮询即心跳，页面关闭翻 left 位，
# 只存内存——没必要每 1.5 秒为每个玩家写一次 state.json
PRESENCE = {}  # room code -> {"black"/"white": last poll ts, "leftB"/"leftW": left ts (0 = here),
               #                 "specs": {token: {"name": str, "seen": ts, "chatAt": ts}},
               #                 "chatB"/"chatW": last chat ts, "chat": [{"n": name, "t": text}]}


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
