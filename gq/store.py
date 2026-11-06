# -*- coding: utf-8 -*-
"""gq.store -- 状态层（P0 重构步骤 1，从 app.py 原样搬出）

含：项目根路径、state.json 读写（带并发重试 + 线程唯一 tmp 名，别改）、
数据文件缓存（题库/卡片/表情包，只在进程启动时读一次，改 data/*.json 必须重启）。
本模块不依赖 app.py 的任何东西；上层（app.py / gq.auth / gq.points）从这里 import。
"""
import json
import os
import threading
import time
import uuid

# gq/store.py 的上一级 = 项目根（原 app.py 的 ROOT）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(ROOT, "state.json")
PERSONALITIES = os.path.join(ROOT, "data", "personalities.json")
STICKERS = os.path.join(ROOT, "data", "stickers.json")
LOCK = threading.RLock()


def load_card_ids():
    try:
        with open(PERSONALITIES, encoding="utf-8") as f:
            return {str(t["id"]) for t in json.load(f)}
    except (ValueError, OSError, KeyError):
        return set()


def load_master(path):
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
for c in STICKER_DATA:
    if isinstance(c, dict) and c.get("id") and c.get("rarity"):
        cid = str(c["id"])
        STICKER_IDS.add(cid)
        STICKER_POOL.setdefault(str(c["rarity"]), []).append(cid)
        STICKER_LABELS[cid] = str(c.get("label") or ("No." + cid))


def next_id(prefix):
    # random short code: survives restarts without colliding with stored ids
    return prefix + uuid.uuid4().hex[:10]


def load_words(game):
    # re-read on every call so spy/draw word files can be hot-swapped without a restart
    path = os.path.join(ROOT, "data", ("spy_words.json" if game == "spy" else "draw_words.json"))
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, list) and d else []
    except (ValueError, OSError):
        return []


def today():
    return time.strftime("%Y-%m-%d")


def normalize(data):
    data.setdefault("hidden", [])
    data.setdefault("messages", [])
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
            m["card"] = None  # 历史脏数据自愈：旧测试留过非法卡 id，会让前端认领墙渲染崩溃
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


def save_state(data):
    # per-thread tmp name: two writers must never share one tmp file
    tmp = "%s.%d.tmp" % (STATE, threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    # Windows 上目标文件被瞬时占用（读方正在开 / 杀毒索引）replace 会拒绝：
    # 短重试三次，和 load_state 的读重试对偶
    last_err = None
    for attempt in range(3):
        try:
            os.replace(tmp, STATE)
            return
        except PermissionError as e:
            last_err = e
            time.sleep(0.01 * (attempt + 1))
    raise last_err
