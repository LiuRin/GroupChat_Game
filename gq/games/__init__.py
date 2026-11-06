# -*- coding: utf-8 -*-
"""gq.games -- P2 单人游戏 + 多人游戏模块包。

每个游戏一个模块，模块底部 register() 自注册（gq.registry），app.py 查表分发。
规格与防伪等级见 docs/ROADMAP.md「2026-11-05 晚批」。

共享的在线心跳 / 房间基建已于 I-04 批次 A 上移 gq.rooms（连接层 + 房间层 +
牌桌路由壳）；此处 re-export 只为兼容老 import（draw 等 B 批待迁移模块），
新代码请直接 from gq.rooms import ...。
"""
from gq.rooms import (PRESENCE, beat, find_player, is_gone, prune_members)  # noqa: F401
