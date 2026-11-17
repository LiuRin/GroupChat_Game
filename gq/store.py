# -*- coding: utf-8 -*-
"""gq.store -- 状态层（P0 重构步骤 1，从 app.py 原样搬出）

含：项目根路径、state.json 读写（带并发重试 + 线程唯一 tmp 名，别改）、
数据文件缓存（题库/卡片/表情包；进程启动读一次，运行中经 refresh_master() 热刷新，
见下面的热加载段）。本模块不依赖 app.py 的任何东西；上层（app.py / gq.auth / gq.points）
从这里 import。

最容易踩的三点：`LOCK` 只管进程内（跨进程看 acquire_state_lock）；写盘是全量覆盖，
没有增量路径；`data/*.json` 的缓存是 import 期一次性读的，**但改完配置不再必须重启**——
请求入口会走 refresh_master() 热刷新（旧 id 缺失这类危险变更会被拒绝，提示重启）。
"""
import json
import os
import sys
import threading
import time
import uuid

# gq/store.py 的上一级 = 项目根（原 app.py 的 ROOT）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# state 路径可用环境变量 GQ_STATE 指到别处：并行调试 / 隔离实例各用各的 state，
# 不再需要复制整个项目目录（2026-11-06 并行隔离批）。不设 = 默认项目根 state.json。
STATE = os.environ.get("GQ_STATE") or os.path.join(ROOT, "state.json")
PERSONALITIES = os.path.join(ROOT, "data", "personalities.json")
QUESTIONS = os.path.join(ROOT, "data", "questions.json")
STICKERS = os.path.join(ROOT, "data", "stickers.json")
# 进程内可重入锁：load_state → 改 → save_state 整段必须持它。跨进程互斥不归它管
# （见下面的 acquire_state_lock），所以裸跑两个实例照样会互相覆盖。
LOCK = threading.RLock()


# ---- 单写者锁（2026-11-06 并行隔离批） ----
# LOCK 是进程内锁，跨进程无互斥：同目录两个 app.py 实例会 load→改→save 互相覆盖。
# 这里用 OS 级文件锁（Windows=msvcrt / POSIX=fcntl）兜底：进程退出或崩溃时内核自动
# 释放，无 stale 文件清理问题。app.py 启动和 ops.py 写命令共用；只读工具 import 不抢锁。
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


def release_state_lock():
    """运维命令结束后释放独占；服务进程由退出自动释放"""
    global _STATE_LOCK_FD
    os.close(_STATE_LOCK_FD)
    _STATE_LOCK_FD = None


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
QUESTIONS_DATA = load_master(QUESTIONS)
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


# ---- data/*.json 热加载（2026-11-16） ----
# 上面的缓存是 import 期一次性读的；玩家在打长局（肉鸽/麻将/斗地主进行中）时
# 「加内容必须重启」是主要痛点，所以请求入口（gate 之后）会调 refresh_master()
# 热刷新。两条铁律：
# 1. **只原地更新，绝不重新赋值**：app.py / gq/*.py 全是 `from gq.store import
#    TYPES_DATA` 这类绑定，换新对象旧引用看不见，等于没刷。
#    list 用 `[:] =`，set/dict 用 clear()+update()。
# 2. **安全契约 = 旧 id 缺失一律拒绝**：小测按 zip(QUESTIONS_DATA, answers) 序号
#    对答案、留言按 card id 关联角色卡、图鉴/卡池按贴纸 id 记 owned——删改已有 id
#    会全线错位。所以三类内容源只接受「尾部追加 + 改文案」，否则拒绝本次刷新并
#    打一行日志（正确行为 = 保持旧数据，提示重启）。
REFRESH_INTERVAL = 1.0  # 秒：请求入口节流，别每个请求把四个文件各 stat 一遍
_refresh_last = 0.0     # time.monotonic()：上次真正尝试刷新的时刻
_master_mtimes = {}     # path -> 上次刷新时看到的 st_mtime_ns（变了才重读文件）


def _refresh_log(msg):
    # 一行到 stderr（journalctl 可查）；flush 保证后台/服务实例也能及时看到
    print("[hot-reload] " + msg, file=sys.stderr, flush=True)


def _refresh_mtime(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def _refresh_one(path, apply_fn):
    """mtime 变了才重读 + 应用；无论成败都记下本次 mtime——同一份坏文件不该
    在节流窗口每到就反复重读刷日志，文件下次被改动 mtime 自然再变。"""
    m = _refresh_mtime(path)
    if m is None or m == _master_mtimes.get(path):
        return
    _master_mtimes[path] = m
    try:
        with open(path, encoding="utf-8") as f:
            new = json.load(f)
    except (ValueError, OSError) as e:
        # 文件正被编辑器写入 / JSON 坏：保留旧数据，绝不把进程搞挂
        _refresh_log("%s 读取失败，沿用旧数据：%s" % (os.path.basename(path), e))
        return
    try:
        apply_fn(new)
    except Exception as e:  # 数据形状出乎意料也不能让请求入口 500
        _refresh_log("%s 刷新失败（已沿用旧数据）：%r" % (os.path.basename(path), e))


def _apply_questions(new):
    if not isinstance(new, list) or not new or not all(isinstance(q, dict) for q in new):
        _refresh_log("questions.json 不是非空题目 list，拒绝刷新（保持旧题库）")
        return
    old_ids = [str(q.get("id")) for q in QUESTIONS_DATA]
    new_ids = [str(q.get("id")) for q in new]
    missing = set(old_ids) - set(new_ids)
    if missing:
        _refresh_log("questions.json 缺旧题 %s，拒绝刷新（小测按题号对答案，删改会错位），"
                     "要删题请重启进程" % sorted(missing))
        return
    # 顺序契约：旧题必须仍是新题库的**前缀**（只许尾部追加）。
    # 中途插入/重排虽然 id 齐全，但会打乱小测 zip(QUESTIONS_DATA, answers) 的序号对位，
    # 必须和删题一样拒绝——这是「契约注释写了、代码也要拦」的补强。
    if new_ids[:len(old_ids)] != old_ids:
        _refresh_log("questions.json 旧题顺序变了（只允许尾部追加，插入或重排会让小测答案错位），"
                     "拒绝刷新；要重排请重启进程")
        return
    QUESTIONS_DATA[:] = new


def _apply_personalities(new):
    if not isinstance(new, list) or not new or not all(isinstance(t, dict) for t in new):
        _refresh_log("personalities.json 不是非空角色卡 list，拒绝刷新（保持旧角色卡）")
        return
    new_ids = {str(t["id"]) for t in new}
    missing = {str(t.get("id")) for t in TYPES_DATA} - new_ids
    if missing:
        _refresh_log("personalities.json 缺旧卡 %s，拒绝刷新（历史留言 card 关联会断），"
                     "要删卡请重启进程" % sorted(missing))
        return
    TYPES_DATA[:] = new
    VALID_CARDS.clear()
    VALID_CARDS.update(new_ids)


def _apply_stickers(new):
    if not isinstance(new, list) or not new:
        _refresh_log("stickers.json 不是非空 list，拒绝刷新（保持旧图鉴）")
        return
    new_ids, new_pool, new_labels = set(), {}, {}
    for c in new:
        # 与 import 期建索引同口径：缺 id/rarity 的脏条目跳过
        if isinstance(c, dict) and c.get("id") and c.get("rarity"):
            cid = str(c["id"])
            new_ids.add(cid)
            new_pool.setdefault(str(c["rarity"]), []).append(cid)
            new_labels[cid] = str(c.get("label") or ("No." + cid))
    if not new_ids:
        _refresh_log("stickers.json 没有合法条目（缺 id/rarity），拒绝刷新（保持旧图鉴）")
        return
    missing = STICKER_IDS - new_ids
    if missing:
        _refresh_log("stickers.json 缺旧贴纸 %s，拒绝刷新（owned 图鉴/卡池会错位），"
                     "要删卡请重启进程" % sorted(missing))
        return
    STICKER_DATA[:] = new
    STICKER_IDS.clear()
    STICKER_IDS.update(new_ids)
    STICKER_POOL.clear()
    STICKER_POOL.update(new_pool)
    STICKER_LABELS.clear()
    STICKER_LABELS.update(new_labels)


def refresh_master():
    """数据热刷新入口：请求在 gate 之后各调一次（do_GET / do_POST）。

    1 秒节流（monotonic）+ mtime 缓存：绝大多数请求只多一次时间戳比较就返回。
    持 LOCK（可重入）：刷新期间与其他业务的 state 读改写串行化，避免玩家请求
    看到半更新状态。gacha.json 的 CONF 与贴纸稀有度表住在 gq.gacha 名下，
    由 gacha.refresh() 自查 mtime 并原地更新（这里延迟 import，避免 import 期环）。
    """
    global _refresh_last
    now = time.monotonic()
    if now - _refresh_last < REFRESH_INTERVAL:
        return
    _refresh_last = now
    with LOCK:
        _refresh_one(QUESTIONS, _apply_questions)
        _refresh_one(PERSONALITIES, _apply_personalities)
        _refresh_one(STICKERS, _apply_stickers)
        try:
            from gq import gacha as _gacha_mod
            _gacha_mod.refresh()
        except Exception as e:  # 抽卡配置刷不动不该影响本次请求
            _refresh_log("gacha 配置刷新失败（沿用旧配置）：%r" % e)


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
    data.setdefault("farm", {})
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


class StateReadError(OSError):
    """已有账本读取失败；禁止将它当作空站继续写入"""


class StateWriteError(OSError):
    """账本落盘失败；请求护栏返回可读错误，完整原因仅记服务端日志"""


def load_state():
    """每次读取新快照；仅文件不存在时初始化，已有文件读取失败必须中断"""
    # Windows 读操作可能短暂撞上 replace 的共享冲突，保留三次重试
    for attempt in range(3):
        try:
            with open(STATE, encoding="utf-8") as f:
                return normalize(json.load(f))
        except FileNotFoundError:
            return normalize({"hidden": [], "messages": [], "scores": []})
        except (ValueError, OSError) as e:
            if attempt == 2:
                raise StateReadError("读取账本失败：%s" % e) from e
            time.sleep(0.01 * (attempt + 1))


def save_state(data):
    """先写线程独占临时文件，再原子替换；失败保留原账本并抛 StateWriteError"""
    tmp = "%s.%d.tmp" % (STATE, threading.get_ident())
    try:
        for attempt in range(3):
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                break
            except OSError as e:
                if attempt == 2:
                    raise StateWriteError("写临时文件失败：%s" % e) from e
                time.sleep(0.01 * (attempt + 1))
        for attempt in range(3):
            try:
                os.replace(tmp, STATE)
                return
            except PermissionError as e:
                if attempt == 2:
                    raise StateWriteError("替换账本失败：%s" % e) from e
                time.sleep(0.01 * (attempt + 1))
            except OSError as e:
                raise StateWriteError("替换账本失败：%s" % e) from e
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass  # 替换成功时临时文件已不存在；清理失败不能掩盖原写盘异常
