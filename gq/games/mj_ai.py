# -*- coding: utf-8 -*-
"""gq.games.mj_ai -- 璃魂麻将 AI（v1 启发式贪心，2026-11-12 拍板）

纯决策模块：只读 room、返回「建议」，**不改任何状态**——执行全走 gq.games.mj 的
既有入口（mj_discard/mj_do_call/mj_tsumo/...），AI 的建议过时或非法会被原样拒绝，
不会绕过服务端权威。也因此本文件不 import mj.py（mj.py import 本文件，倒着会环）。

强度档（用户拍板 v1）：
  打牌  逐张候选算向听取最小；平手时先防守后牌效——有立直对手打现物，
        没有则优先孤张、避让宝牌张；
  鸣牌  荣和必和；碰/杠/吃以「向听变好」为唯一门槛；
  手番  自摸 > 暗杠 > 加杠 > 立直（门清听牌 + 1000 点就立）> 摸打；
  其他  九种九牌不宣告、立直后摸切（执行层本来就强制）。
升级路径：把这里的决策函数换成 mjai 协议后端（如 Mortal）即可，mj.py 侧接口不动。
"""
from mahjong.shanten import Shanten

# 136 格式红五（与 mj.AKA 同值——不 import，拷这份是为了零环）
_AKA = (16, 52, 88)


def t34(t):
    """136 id -> 34 型（//4）。与 gq.games.mj.t34 同口径。"""
    return t // 4


def _dora_types(room):
    """当前亮出的宝牌指示牌对应的宝牌 34 型集合（打牌时避让）。"""
    out = set()
    for t in room.get("deadwall", [])[:room.get("doraCount", 1)]:
        i = t34(t)
        if i < 27:
            out.add(i // 9 * 9 + (i % 9 + 1) % 9)
        elif i < 31:
            out.add((i - 27 + 1) % 4 + 27)
        else:
            out.add((i - 30 + 1) % 3 + 30)
    return out


def _shanten(arr, has_melds):
    """闭门 34 型计数数组的向听数；副露由库按张数自推（M-06 口径）。"""
    return Shanten().calculate_shanten(arr, use_chiitoitsu=not has_melds,
                                       use_kokushi=not has_melds)


def _loose(ty):
    """散张先打序：字牌 0 < 幺九 1 < 中张 2（越靠前越该先出手）。"""
    if ty >= 27:
        return 0
    return 1 if ty % 9 in (0, 8) else 2


def bot_discard(room, token):
    """建议打出的 136 id；空手牌返回 None。

    评分序：向听数最小 > 最安全 > 孤张 > 散张（字牌<幺九<中张）> 非宝牌张。
    安全度：有立直对手时，其牌河内的牌型（现物）= 2，字牌 = 1，其余 = 0；
    没有立直对手时安全度恒 0（此时孤张/散张/宝牌三项说了算）。
    """
    pool = list(room["hands"].get(token) or [])
    if room.get("drawn") is not None:
        pool.append(room["drawn"])
    if not pool:
        return None
    melds = room["melds"].get(token) or []
    dora = _dora_types(room)
    riichi_rivers = [set(t34(d["t"]) for d in (room["rivers"].get(p["token"]) or []))
                     for p in room["players"] if room["riichi"].get(p["token"])]
    best, best_key = None, None
    for ty in {t34(t) for t in pool}:
        ids = [t for t in pool if t34(t) == ty]
        # 同型多张时优先打出非红五那张（红五是宝牌，能留就留）
        tile = next((t for t in ids if t not in _AKA), ids[0])
        arr = [0] * 34
        for t in pool:
            if t != tile:
                arr[t34(t)] += 1
        if sum(arr) % 3 == 0:
            # 打完剩 12 张（纯 13 张无摸牌的手番）喂不了库：补一张同型当「摸回」，
            # 各候选同规则补，相对序不变——只为可比，不代表真实向听
            arr[ty] += 1
        sh = _shanten(arr, melds)
        safe = 0
        if riichi_rivers:
            safe = 2 if all(ty in r for r in riichi_rivers) else (1 if ty >= 27 else 0)
        key = (sh, -safe, arr[ty], _loose(ty), 1 if ty in dora else 0, ty)
        if best_key is None or key < best_key:
            best, best_key = tile, key
    return best


def bot_claim(room, seat, pending):
    """鸣牌窗口决策。返回 ("ron", None) / (kind, tiles) / None = 过。

    kind ∈ pon/kan/chi，tiles = 组副露用的手里牌（136 id）。门槛只有一条：
    鸣完之后向听数要比不鸣小——宁可过也不拆好牌型。
    """
    kinds = (pending.get("offers") or {}).get(seat) or []
    if "ron" in kinds:
        return ("ron", None)
    p = room["players"][seat]
    hand = room["hands"].get(p["token"]) or []
    melds = room["melds"].get(p["token"]) or []
    tile = pending.get("tile")
    if tile is None:
        return None
    d = t34(tile)
    arr0 = [0] * 34
    for t in hand:
        arr0[t34(t)] += 1
    sh0 = _shanten(arr0, melds)

    def after(drop_types, extra_meld=1):
        arr = list(arr0)
        for ty in drop_types:
            arr[ty] -= 1
        return _shanten(arr, len(melds) + extra_meld)

    # 明杠 > 碰 > 吃（与服务端优先级一致；库校验不过由执行层兜底当「过」）
    if "kan" in kinds:
        if arr0[d] >= 3 and after([d] * 3) < sh0:
            return ("kan", [t for t in hand if t34(t) == d][:3])
    if "pon" in kinds:
        if arr0[d] >= 2 and after([d] * 2) < sh0:
            return ("pon", [t for t in hand if t34(t) == d][:2])
    if "chi" in kinds and d < 27:
        base = d // 9 * 9
        best = None
        # 与鸣牌张 d 拼成顺子的三种两两组合；越界（跨花色）的先滤掉
        for pair in ((d - 2, d - 1), (d - 1, d + 1), (d + 1, d + 2)):
            if pair[0] < base or pair[1] > base + 8 or arr0[pair[0]] < 1 or arr0[pair[1]] < 1:
                continue
            s = after(list(pair))
            if s < sh0 and (best is None or s < best[0]):
                best = (s, pair)
        if best:
            picks = []
            for ty in best[1]:
                picks.append(next(t for t in hand if t34(t) == ty))
            return ("chi", picks)
    return None
