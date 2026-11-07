# -*- coding: utf-8 -*-
"""gq -- group-quiz 服务端包（P0 模块化重构）。

拆分计划见 docs/ROADMAP.md「P0 模块化重构」：
store(状态) → auth(鉴权) → points(经济) → games/*(各游戏) → app.py 只留 HTTP 与装配。
"""
