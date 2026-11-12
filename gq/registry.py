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

实际签名还多两个可选参数（上面的列表写于批次 A，后加的）：state_fn = 自定义
GET /api/{name}/state（有它就不走 view/tick，gomoku/duel/spy/draw 在用）、tier_fn = 该游戏的
段位函数（app.py 查表调用，没注册则前端段位显示「—」）。
坑：重复 register 同名会整条覆盖 GAMES[name]，而 ROOM_GAMES 只会追加——改名要两处都照顾到。
启动时 app.py 用 pkgutil 遍历 gq/games/ 逐个 import：放个新 py 文件就会被自动注册，不用登记。
"""

# 运行期只读：各游戏模块 import 时写入一次，路由分发逐请求查表，所以整张表不加锁。
# 字段集合实际还含 tier_fn（见 register）；下面这行注释写于批次 A、没列全。
GAMES = {}  # name -> {"routes": dict, "view": fn|None, "tick": fn|None, "state_fn": fn|None, "playing_ttl": int|None}

# 房间游戏名单（房号分配 / room/leave / 大厅的唯一事实源）。spy/draw/duel 是 B 批
# 待迁移的老游戏，先占位——与 2026-11-06 前 app.py 硬编码元组逐一相同，零漂移；
# 新游戏 register(room_game=True) 自行追加。
# 是 list 不是 set：房号分配（rooms.all_taken_codes）与大厅都读它，去重靠下面的 in 判断。
# gomoku 刻意不在这张名单里（它有自己的路由）；它的房号避让由 all_taken_codes 单独补上。
ROOM_GAMES = ["spy", "draw", "duel", "ddz", "mj"]


def register(name, routes, view=None, tick=None, room_game=False, playing_ttl=None,
             state_fn=None, tier_fn=None, max_players=None, bot_fill=False):
    """注册一个游戏（在游戏模块底部调一次，import 即生效）。

    routes 是位置参数、没有默认值——只有 view/state_fn 的模块也得显式传 None。
    name 直接当 URL 段用（`/api/{name}/action`），同时是 state.json 里 rooms 的挂载键：
    改名 = 老客户端全部 404，老房间也读不出来。
    bot_fill：壳层 start 允许用 AI 补空位开局（startOpts.ai 声明要补几个，
    详见 rooms.shared_room_shell 的 start 与该游戏 start_fn 的补位实现）。
    """
    # 整条覆盖：想给已注册的游戏补字段，必须把原有字段一起传回，否则会被 None 冲掉。
    # routes=None 等价 {}；playing_ttl=None 时由 rooms.shared_ttl 回落到默认 TTL。
    # view 与 state_fn 同时传时，GET state 优先走 state_fn（app.py 先查它），view 形同虚设。
    GAMES[name] = {"routes": routes or {}, "view": view, "tick": tick,
                   "state_fn": state_fn, "playing_ttl": playing_ttl,
                   "tier_fn": tier_fn, "max_players": max_players,
                   "bot_fill": bool(bot_fill)}
    # 去重靠 list 的 in：同一游戏重复 register(room_game=True) 也只占一条
    if room_game and name not in ROOM_GAMES:
        ROOM_GAMES.append(name)
