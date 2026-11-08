# -*- coding: utf-8 -*-
"""gq.store -- 状态层（P0 重构步骤 1，从 app.py 原样搬出）

含：项目根路径、state.json 读写（带并发重试 + 线程唯一 tmp 名，别改）、
数据文件缓存（题库/卡片/表情包，只在进程启动时读一次，改 data/*.json 必须重启）。
本模块不依赖 app.py 的任何东西；上层（app.py / gq.auth / gq.points）从这里 import。

最容易踩的三点：`LOCK` 只管进程内（跨进程看 acquire_state_lock）；写盘是全量覆盖，
没有增量路径；`data/*.json` 的缓存是 import 期一次性读的，改完配置必须重启进程。
"""
import json
import os
import threading
import time
import uuid

# gq/store.py 的上一级 = 项目根（原 app.py 的 ROOT）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# state 路径可用环境变量 GQ_STATE 指到别处：并行调试 / 隔离实例各用各的 state，
# 不再需要复制整个项目目录（2026-11-06 并行隔离批）。不设 = 默认项目根 state.json。
STATE = os.environ.get("GQ_STATE") or os.path.join(ROOT, "state.json")
PERSONALITIES = os.path.join(ROOT, "data", "personalities.json")
STICKERS = os.path.join(ROOT, "data", "stickers.json")
# 进程内可重入锁：load_state → 改 → save_state 整段必须持它。跨进程互斥不归它管
# （见下面的 acquire_state_lock），所以裸跑两个实例照样会互相覆盖。
LOCK = threading.RLock()


# ---- 单写者锁（2026-11-06 并行隔离批） ----
# LOCK 是进程内锁，跨进程无互斥：同目录两个 app.py 实例会 load→改→save 互相覆盖。
# 这里用 OS 级文件锁（Windows=msvcrt / POSIX=fcntl）兜底：进程退出或崩溃时内核自动
# 释放，无 stale 文件清理问题。只在 app.py 的 __main__ 入口调用——ops.py / regress.py
# / validate.py 等工具进程 import 本模块不抢锁。
_STATE_LOCK_FD = None


def acquire_state_lock():
    """非阻塞独占 STATE；抢到返回 True（锁保持到进程退出），抢不到返回 False。"""
    global _STATE_LOCK_FD
    # 锁文件与 state 同目录；靠内核在进程退出/崩溃时自动释放，残留 .lock 文件本身无害
    fd = os.open(STATE + ".lock", os.O_CREAT | os.O_RDWR)
    try:
        try:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError:
        os.close(fd)
        return False
    os.ftruncate(fd, 0)
    os.write(fd, ("pid=%d state=%s\n" % (os.getpid(), STATE)).encode())
    _STATE_LOCK_FD = fd  # 故意不关闭：锁保持到进程退出，由内核释放
    return True


def load_card_ids():
    """合法角色卡 id 集合；文件缺失/损坏回落空集——此时 normalize 会把所有 card 清成 None。"""
    try:
        with open(PERSONALITIES, encoding="utf-8") as f:
            return {str(t["id"]) for t in json.load(f)}
    except (ValueError, OSError, KeyError):
        return set()


def load_master(path):
    """读 data/*.json；读取或解析失败回落空 list（宁可少个功能，也不让进程起不来）。"""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (ValueError, OSError):
        return []


VALID_CARDS = load_card_ids()
TYPES_DATA = load_master(PERSONALITIES)
QUESTIONS_DATA = load_master(os.path.join(ROOT, "data", "questions.json"))
STICKER_DATA = load_master(STICKERS)
STICKER_IDS = set()
STICKER_POOL = {}
STICKER_LABELS = {}
# 模块级一次性建索引：缺 id 或 rarity 的脏条目直接跳过（进不了卡池，也不算进图鉴）
for c in STICKER_DATA:
    if isinstance(c, dict) and c.get("id") and c.get("rarity"):
        cid = str(c["id"])
        STICKER_IDS.add(cid)
        STICKER_POOL.setdefault(str(c["rarity"]), []).append(cid)
        # 缺 label 时用 "No.<id>" 兜底，前端原样显示
        STICKER_LABELS[cid] = str(c.get("label") or ("No." + cid))


def next_id(prefix):
    # random short code: survives restarts without colliding with stored ids
    return prefix + uuid.uuid4().hex[:10]


def load_words(game):
    """读卧底/画猜词库（每次调用都重读，允许热替换）；内容不是非空 list 就回落 []。"""
    # re-read on every call so spy/draw word files can be hot-swapped without a restart
    path = os.path.join(ROOT, "data", ("spy_words.json" if game == "spy" else "draw_words.json"))
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, list) and d else []
    except (ValueError, OSError):
        return []


def today():
    """本地日期 `YYYY-MM-DD`：每日计数、收益曲线、战报跨天的分界都按它算（用服务器时区）。"""
    return time.strftime("%Y-%m-%d")


def registered_pass(data, pid):
    """该通行证是否绑定到注册账号（`users` 里任一账号的 `pass`）。匿名通行证 = False。

    不靠 rec 里的标记，直接查 users：老账号（含历史上先匿名后 `link` 注册的）都能判，
    上线不需要任何数据迁移；匿名 pass 注册后 users.pass 就是它，立刻变 True。
    """
    if not pid:
        return False
    return any((u or {}).get("pass") == pid for u in (data.get("users") or {}).values())


def normalize(data):
    """补齐顶层键 + 逐条自愈 message/comment（补 id、清非法 card）；只改内存，返回同一个 dict。

    它是 load_state 的唯一出口：旧 state.json 全靠这里兼容，新增顶层键必须在这儿 setdefault，
    否则第一次读到老文件时上层会 KeyError。
    """
    data.setdefault("hidden", [])
    data.setdefault("messages", [])
    data.setdefault("maintenance", {})
    data.setdefault("scores", [])
    data.setdefault("scores_avg", [])  # 反应测试平均榜（5 轮取平均，刷不了）
    data.setdefault("gomoku", {"rooms": {}})
    data.setdefault("passes", {})
    data.setdefault("users", {})
    for i, m in enumerate(data["messages"]):
        if not isinstance(m, dict):
            continue
        m.setdefault("id", "m%04d" % (i + 1))
        m.setdefault("card", None)
        if m.get("card") not in VALID_CARDS:
            m["card"] = None  # 历史脏数据自愈：旧测试留过非法卡 id，会让前端角色认领分组渲染崩溃
        m.setdefault("comments", [])
        if not isinstance(m["comments"], list):
            m["comments"] = []
        for c in m["comments"]:
            if isinstance(c, dict):
                c.setdefault("id", next_id("c"))
                c.setdefault("text", "")
    if not isinstance(data["hidden"], list):
        data["hidden"] = []
    if not isinstance(data["scores"], list):
        data["scores"] = []
    if not isinstance(data["scores_avg"], list):
        data["scores_avg"] = []
    return data


def load_state():
    """读 state：每次都是新解析出来的 dict（改它不会自动落盘）；读不到就返回空骨架，不抛异常。"""
    # browsers poll this file every second or two; on Windows a read can collide
    # with os.replace (sharing violation) -- retry briefly instead of "losing" everything
    last_err = None
    for attempt in range(3):
        try:
            if not os.path.exists(STATE):
                return normalize({"hidden": [], "messages": [], "scores": []})
            with open(STATE, encoding="utf-8") as f:
                return normalize(json.load(f))
        except (ValueError, OSError) as e:
            last_err = e
            time.sleep(0.01 * (attempt + 1))
    return normalize({"hidden": [], "messages": [], "scores": []})


class StateWriteError(OSError):
    """state.json 落盘最终失败（磁盘满 / 只读盘 / 权限），errno 已拼进文案。

    app.py 的请求护栏捕它回可读 500；业务层不要裸捕它吞掉——写不进去必须让上层知道。
    """


def save_state(data):
    """全量覆盖写：先写本线程独占的 tmp，再 os.replace 原子替换。

    三次重试都失败会 raise——宁可让上层报 500，也不静默丢数据。
    2026-11-08 线上事故加固：磁盘异常时异常冲出 HTTP handler 会把连接直接炸断
    （前置隧道包成空 502，前端只能显示「连不上了」，真正原因全被吞掉）。现在：
      ① replace 连败后退化为**直接覆盖写 STATE**（丢原子性保可用性——写不进去比
         非原子更糟，目标文件本来就是我们的完整快照）；
      ② 最终失败抛 StateWriteError（带两步的 errno 文案），journalctl 留完整栈。
    """
    # per-thread tmp name: two writers must never share one tmp file
    tmp = "%s.%d.tmp" % (STATE, threading.get_ident())
    last_err = None
    for attempt in range(3):
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            last_err = None
            break
        except OSError as e:
            last_err = e
            time.sleep(0.01 * (attempt + 1))
    if last_err is not None:
        # tmp 写不进去（多半是磁盘满 / 只读盘）：直写目标文件再试一次，死马当活马医
        try:
            with open(STATE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return
        except OSError as e2:
            raise StateWriteError("写临时文件失败：%s；直写失败：%s" % (last_err, e2))
    # Windows 上目标文件被瞬时占用（读方正在开 / 杀毒索引）replace 会拒绝：
    # 短重试三次，和 load_state 的读重试对偶
    for attempt in range(3):
        try:
            os.replace(tmp, STATE)
            return
        except PermissionError as e:
            last_err = e
            time.sleep(0.01 * (attempt + 1))
    try:
        # replace 退路：直接覆盖写。原子性换成可用性：调用方的读改写已经持 LOCK，
        # 交错覆盖的窗口远小于「整站写功能瘫痪」的代价
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        try:
            os.remove(tmp)
        except OSError:
            pass
        return
    except OSError as e2:
        raise StateWriteError("替换失败：%s；直写失败：%s" % (last_err, e2))
