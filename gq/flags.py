# -*- coding: utf-8 -*-
"""gq.flags -- 运维小开关（维护 / 特性 flag），独立 data/flags.json，读多写少。

为什么独立文件：维护开关以前写在 state.maintenance，而 state 被服务独占锁着，
改一次必须停服（docs/OPS.md 第一节旧流程）。开关本质是「读多写少的小配置」，
独立文件 + mtime 缓存读即可：不碰账本、不停服、写完 ≤1 秒生效。

分工：
  - 写操作归 ops.py maint（tmp + os.replace 原子写，经 app.write_flags_file）与
    app.py 启动迁移；**本模块只读**。
  - 读操作（每个游戏请求的 _maint_check、GET /api/flags）走 load_flags()。

文件缺失 / 坏 JSON / 正在被写 → 空配置 + 一行日志，绝不抛——读开关不能把请求搞挂。
GQ_FLAGS_PATH 环境变量可把文件指到别处（对齐 gq.store 的 GQ_STATE 惯例，隔离测试用）。
"""
import json
import os
import sys
import time

from gq.store import ROOT

FLAGS_PATH = os.environ.get("GQ_FLAGS_PATH") or os.path.join(ROOT, "data", "flags.json")
REFRESH_INTERVAL = 1.0  # 秒：mtime 节流，别每个请求都 stat（改完最迟 1 秒生效）

_cache = {"last": 0.0, "mtime": None, "data": {"maintenance": {}, "features": {}}}


def _log(msg):
    print("[flags] " + msg, file=sys.stderr, flush=True)


def _empty():
    return {"maintenance": {}, "features": {}}


def load_flags():
    """读当前 flags：1 秒节流 + mtime 缓存；缺失/坏文件回落空配置并只记一次日志。

    返回共享 dict（调用方只读，别改）；形状固定 {"maintenance": {...}, "features": {...}}，
    两个键下都只收 dict 条目，脏结构整体丢弃当空配置。
    """
    now = time.monotonic()
    if now - _cache["last"] < REFRESH_INTERVAL:
        return _cache["data"]
    _cache["last"] = now
    try:
        m = os.stat(FLAGS_PATH).st_mtime_ns
    except OSError:
        if _cache["mtime"] is not None:
            _log("flags.json 没了（可能被运维临时移走），按空配置处理")
        _cache["mtime"] = None
        _cache["data"] = _empty()
        return _cache["data"]
    if m == _cache["mtime"]:
        return _cache["data"]
    _cache["mtime"] = m          # 无论成败都记下 mtime：同一份坏文件不反复重读刷日志
    try:
        with open(FLAGS_PATH, encoding="utf-8") as f:
            raw = json.load(f)
    except (ValueError, OSError) as e:
        _log("flags.json 读取失败，按空配置处理：%s" % e)
        _cache["data"] = _empty()
        return _cache["data"]
    data = _empty()
    if isinstance(raw, dict):
        for key in ("maintenance", "features"):
            val = raw.get(key)
            if not isinstance(val, dict):
                continue
            if key == "maintenance":
                # 条目必须是 dict（{"on": true, "reason": "..."}）；脏条目整条丢弃，
                # 否则 is_maint 里 ent.get("on") 会被布尔/字符串炸掉
                data[key] = {str(k): v for k, v in val.items() if isinstance(v, dict)}
            else:
                # features 的值可能是布尔/数字（特性开关），不过滤类型
                data[key] = dict(val)
    _cache["data"] = data
    return _cache["data"]


def is_maint(game):
    """该游戏是否维护中。"""
    ent = load_flags().get("maintenance", {}).get(game)
    return bool(ent and ent.get("on"))


def reason(game):
    """维护原因文案（没写原因用全站缺省，与旧 state.maintenance 口径一致）。"""
    ent = load_flags().get("maintenance", {}).get(game) or {}
    return str(ent.get("reason") or "维护中，稍后再来")


def maint_entry(game):
    """维护条目的语义视图：{mode, reason}；没开返回 None。

    mode 两档：
      - "entry"：计划更新用。只拦「进入 / 开新局」，放行进行中的局（app._maint_check
        按动作名判断）；
      - "hard"：紧急止血用。整局全拦（连进行中的轮询/动作一起 503）。
    旧数据/写错的值一律按 "hard"（安全默认，宁可多拦）。
    """
    ent = load_flags().get("maintenance", {}).get(game)
    if not (ent and ent.get("on")):
        return None
    mode = ent.get("mode")
    if mode not in ("entry", "hard"):
        mode = "hard"
    return {"mode": mode, "reason": str(ent.get("reason") or "维护中，稍后再来")}


def all_flags():
    """供 GET /api/flags 下发的只读快照（形状即文件形状，缺键补空）。"""
    return load_flags()
