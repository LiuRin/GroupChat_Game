# -*- coding: utf-8 -*-
"""gq.playlog -- 游玩日志（2026-11-05 晚用户拍板：P1 基建）

每局游戏结束追加一行到 plays.db（SQLite，标准库），只写不改、从不阻塞游戏：
log_play 永不抛异常，写失败就静默放弃。统计入口 = `python3 ops.py plays`
（只读 WAL 连接，服务运行中随时可看），关服时就是一份全量战报。

埋点位置：反应测试提交 / 五子棋终局 / 手速结算 / 卧底终局 / 画猜命中，
以及 P2 六个单人游戏的提交接口。plays.db 不进 git（.gitignore 已挡）。
"""
import json
import os
import sqlite3
import threading
import time

from gq.store import ROOT

_DB = os.path.join(ROOT, "plays.db")
_lock = threading.Lock()
_conn = None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS plays (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    ts     TEXT NOT NULL,
    game   TEXT NOT NULL,
    pid    TEXT DEFAULT '',
    name   TEXT DEFAULT '',
    result TEXT DEFAULT '',
    score  INTEGER,
    extra  TEXT
);
CREATE INDEX IF NOT EXISTS idx_plays_game ON plays(game, ts);
"""


def _get():
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(_DB, check_same_thread=False)
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(_SCHEMA)
        _conn.commit()
    return _conn


def log_play(game, pid=None, name=None, result=None, score=None, extra=None):
    """追加一局记录。任何失败都静默吞掉——日志绝不拖垮游戏本身。"""
    try:
        with _lock:
            c = _get()
            c.execute(
                "INSERT INTO plays (ts, game, pid, name, result, score, extra)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (time.strftime("%Y-%m-%d %H:%M:%S"), str(game)[:24], str(pid or "")[:64],
                 str(name or "")[:48], str(result or "")[:24],
                 int(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
                 json.dumps(extra, ensure_ascii=False)[:500] if extra else None))
            c.commit()
    except Exception:
        pass


def summary(game=None, days=None):
    """只读汇总：按游戏/按人统计。ops.py plays 用；服务运行中可随时调。"""
    out = {"total": 0, "by_game": [], "top": []}
    try:
        with _lock:
            c = _get()
            where, args = [], []
            if game:
                where.append("game = ?")
                args.append(game)
            if days:
                where.append("ts >= ?")
                args.append(time.strftime("%Y-%m-%d %H:%M:%S",
                                          time.localtime(time.time() - days * 86400)))
            w = (" WHERE " + " AND ".join(where)) if where else ""
            out["total"] = c.execute("SELECT COUNT(*) FROM plays" + w, args).fetchone()[0]
            out["by_game"] = c.execute(
                "SELECT game, COUNT(*), MAX(ts) FROM plays" + w +
                " GROUP BY game ORDER BY 2 DESC", args).fetchall()
            out["top"] = c.execute(
                "SELECT game, name, COUNT(*), SUM(CASE WHEN result IN ('win','hit','rank1')"
                " THEN 1 ELSE 0 END) FROM plays" + w +
                " GROUP BY game, name ORDER BY 3 DESC LIMIT 20", args).fetchall()
    except Exception as e:
        out["error"] = str(e)
    return out
