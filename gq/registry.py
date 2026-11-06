# -*- coding: utf-8 -*-
"""gq.registry -- 系统层·游戏注册表（I-04 批次 A 新建）

游戏模块 import 即自注册；app.py 的 `/api/` 兜底分发查表，**不再为单个游戏改路由链**。
协议刻意最小（不做配置文件 / 插件 DSL）：一个游戏 = gq/games/ 下一个 py 文件 + 模块底部
一次 register()。

  register(name, routes, view=None, tick=None, room_game=False, playing_ttl=None)

  name         游戏名，即 `/api/{name}/{action}` 与 state.json 里 rooms 的挂载键
  routes       {action: fn(h, payload)}，h 即 HTTP handler，回包 h._json（C 批换 ctx）
  view/tick    房间游戏可选：view(room, code, token, now) / tick(room, data, now) -> bool，
               供通用的 GET /api/{name}/state 处理器使用（惰性 tick，draw_tick 先例）。
               farm 这类无房间 / 无回合的异步游戏只填 routes，view/tick 留空。
  room_game    True 时名字进 ROOM_GAMES（房号分配 / room/leave / 大厅按此名单工作）
  playing_ttl  覆盖对局中的房间回收 TTL（默认 SHARED_PLAYING_TTL，duel 特例已内建）

系统层与游戏层的边界（validate.py 强制）：游戏模块只准 import
gq.{auth,store,points,playlog,rooms,registry} + gq.games 包内 + 标准库 + vendored mahjong，
禁止 import app.py。
"""

GAMES = {}  # name -> {"routes": dict, "view": fn|None, "tick": fn|None, "state_fn": fn|None, "playing_ttl": int|None}

# 房间游戏名单（房号分配 / room/leave / 大厅的唯一事实源）。spy/draw/duel 是 B 批
# 待迁移的老游戏，先占位——与 2026-11-06 前 app.py 硬编码元组逐一相同，零漂移；
# 新游戏 register(room_game=True) 自行追加。
ROOM_GAMES = ["spy", "draw", "duel", "ddz", "mj"]


def register(name, routes, view=None, tick=None, room_game=False, playing_ttl=None,
             state_fn=None, tier_fn=None):
    GAMES[name] = {"routes": routes or {}, "view": view, "tick": tick,
                   "state_fn": state_fn, "playing_ttl": playing_ttl,
                   "tier_fn": tier_fn}
    if room_game and name not in ROOM_GAMES:
        ROOM_GAMES.append(name)
