# -*- coding: utf-8 -*-
"""gq.playlog -- 游玩日志（2026-11-05 晚用户拍板：P1 基建）

每局游戏结束追加一行到 plays.db（SQLite，标准库），只写不改、从不阻塞游戏：
log_play 永不抛异常，写失败就静默放弃。统计入口 = `python3 ops.py plays`
（只读 WAL 连接，服务运行中随时可看），关服时就是一份全量战报。

埋点位置：反应测试提交 / 五子棋终局 / 手速结算 / 卧底终局 / 画猜命中，
以及 P2 六个单人游戏的提交接口。plays.db 不进 git（.gitignore 已挡）。

结构是「一条进程内共享连接 + 一把线程锁」：sqlite 连接不能多线程同时用，所以**所有**访问
（连只读的 summary 也算）都必须持 _lock；WAL 让 ops.py 侧的只读查询不与写事务互斥。
"""
import json
import os
import sqlite3
import threading
import time

from gq.store import ROOT

# GQ_PLAYLOG 可指定隔离实例的日志路径；WAL 模式会额外产生 -wal / -shm 两个文件
DB = os.environ.get("GQ_PLAYLOG") or os.path.join(ROOT, "plays.db")
# 全局单连接 + 单锁：_conn 是惰性建的，check_same_thread=False 只是「允许」跨线程用，
# 真正的串行化靠 _lock
_lock = threading.Lock()
_conn = None

# 建表脚本在进程首次连接时跑一遍（IF NOT EXISTS，幂等）；ts 存的是文本而不是时间戳，
# 所以按时间过滤/排序可以直接做字符串比较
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
    """惰性建连（第一次写才建库）并跑一遍建表脚本。调用方必须持 _lock。"""
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(DB, check_same_thread=False)
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(_SCHEMA)
        _conn.commit()
    return _conn


def log_play(game, pid=None, name=None, result=None, score=None, extra=None):
    """追加一局记录。任何失败都静默吞掉——日志绝不拖垮游戏本身。"""
    try:
        # 从建连到 commit 整段持锁：_conn 是所有线程共用的同一条连接
        with _lock:
            c = _get()
            # 各字段的截断长度（24/64/48/24/500）是防脏数据撑爆行，不是业务限制；
            # score 显式排除 bool——True 会被当成 1 记进榜单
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
                # days 是「往前推 N×86400 秒」得到的时间下界，不是日历日边界
                where.append("ts >= ?")
                args.append(time.strftime("%Y-%m-%d %H:%M:%S",
                                          time.localtime(time.time() - days * 86400)))
            w = (" WHERE " + " AND ".join(where)) if where else ""
            out["total"] = c.execute("SELECT COUNT(*) FROM plays" + w, args).fetchone()[0]
            # ORDER BY 2 / 3 是按 select 列表的列序号排（2 = 次数）：调列顺序会连带改变排序
            out["by_game"] = c.execute(
                "SELECT game, COUNT(*), MAX(ts) FROM plays" + w +
                " GROUP BY game ORDER BY 2 DESC", args).fetchall()
            # result 只有 win / hit / rank1 才算胜场：这是各游戏 log_play 的取值约定，
            # 新游戏想进「胜场」列就得用这三个词之一
            out["top"] = c.execute(
                "SELECT game, name, COUNT(*), SUM(CASE WHEN result IN ('win','hit','rank1')"
                " THEN 1 ELSE 0 END) FROM plays" + w +
                " GROUP BY game, name ORDER BY 3 DESC LIMIT 20", args).fetchall()
    except Exception as e:
        # 出错不抛：回一个带 error 的骨架，ops.py 直接打印（日志工具不该拖垮调用方）
        out["error"] = str(e)
    return out


def plays_hourly_pids(game_ids, ts_from, ts_to):
    """[ts_from, ts_to) 时间段内去重真实玩家数（游戏股市场信号，2026-11-14）。

    口径是市场完整性红线（红队评审 2026-11-14 钉死，改这里=改市场）：
      - COUNT(DISTINCT pid)：同一人一小时刷 N 局只算 1——单人游戏热度因此不可
        零成本自产（红队 P0-1），per-pid 每小时 ≤1 由 DISTINCT 天然成立
      - pid != ''：AI 补位/空 pid 行不入信号（红队 P0-3，mj bot 落库 pid 为空串）
      - result NOT LIKE 'void%'：故障作废局不入信号（gomokuai 引擎故障回滚局）
    查询走 idx_plays_game(game, ts)；库读不到（新实例还没建表）返回 0 不抛。
    """
    ids = [g for g in (game_ids or []) if g]
    if not ids:
        return 0
    try:
        with _lock:
            c = _get()
            # 注意别用 % 格式化拼这句：SQL 里的 'void%' 字面量会撞格式化符号
            q = ("SELECT COUNT(DISTINCT pid) FROM plays WHERE ts >= ? AND ts < ?"
                 " AND pid != '' AND result NOT LIKE 'void%' AND game IN ("
                 + ",".join("?" * len(ids)) + ")")
            return int(c.execute(q, [ts_from, ts_to] + ids).fetchone()[0] or 0)
    except Exception:
        return 0


def plays_recent_pairs(game_ids, ts_from, ts_to):
    """[ts_from, ts_to) 内去重 (game, pid) 对，与 plays_hourly_pids 同红线口径。

    行情页「近1小时活跃」的**实时**展示用（2026-11-19）：一次查询覆盖全部游戏，
    调用方按各股的 signal_ids 自行聚合去重（同一人玩两只股只各算一次，跨游戏
    不合并——与 plays_hourly_pids 的 COUNT(DISTINCT pid) 口径一致）。
    行数 = 一小时内真实玩家×游戏数，量级很小；仍走 idx_plays_game(game, ts)。
    """
    ids = [g for g in (game_ids or []) if g]
    if not ids:
        return []
    try:
        with _lock:
            c = _get()
            q = ("SELECT DISTINCT game, pid FROM plays WHERE ts >= ? AND ts < ?"
                 " AND pid != '' AND result NOT LIKE 'void%' AND game IN ("
                 + ",".join("?" * len(ids)) + ")")
            return c.execute(q, [ts_from, ts_to] + ids).fetchall()
    except Exception:
        return []


def plays_hourly_pid_rows(game_ids, ts_from, ts_to):
    """[ts_from, ts_to) 内 {pid: 该小时完成局数}（与 plays_hourly_pids 同红线口径：
    pid≠''、非 void）。游戏股强度通道用——调用方自行做 per-pid 饱和，
    **裸局数绝不能进信号**（红队 P0-1：一人挂机 30~80 行/小时，免费印 α）。"""
    ids = [g for g in (game_ids or []) if g]
    if not ids:
        return {}
    try:
        with _lock:
            c = _get()
            q = ("SELECT pid, COUNT(*) FROM plays WHERE ts >= ? AND ts < ?"
                 " AND pid != '' AND result NOT LIKE 'void%' AND game IN ("
                 + ",".join("?" * len(ids)) + ") GROUP BY pid")
            return {pid: int(n) for pid, n in c.execute(q, [ts_from, ts_to] + ids).fetchall()}
    except Exception:
        return {}


def plays_hourly_event(game_ids, ts_from, ts_to, marker):
    """[ts_from, ts_to) 内是否存在高光事件行（游戏股事件通道，2026-11-14）。

    marker 是 extra JSON 的子串（如麻将役满 = '"ym": true'，mj_log_hand 埋的
    役满级标记，han≥13）。返回 (1, 触发者显示名) 或 (0, '')——事件是新闻不是
    基本面，**绝不进任何 EMA 基线**（ stocks._step 纪律）。"""
    ids = [g for g in (game_ids or []) if g]
    if not ids or not marker:
        return 0, ""
    try:
        with _lock:
            c = _get()
            q = ("SELECT name FROM plays WHERE ts >= ? AND ts < ?"
                 " AND pid != '' AND result NOT LIKE 'void%' AND extra LIKE ?"
                 " AND game IN (" + ",".join("?" * len(ids)) + ") LIMIT 1")
            row = c.execute(q, [ts_from, ts_to, "%" + marker + "%"] + ids).fetchone()
            return (1, row[0] if row and row[0] else "群友") if row else (0, "")
    except Exception:
        return 0, ""
