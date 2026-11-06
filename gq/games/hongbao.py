# -*- coding: utf-8 -*-
"""gq.games.hongbao -- 官方红包（全站多人，惰性触发；2026-11-05 用户拍板）

规则：
  - 在线 >= 3 人（30 秒心跳窗口）时，随机 8-20 分钟自动开一局
  - 单包 20-30 分随机，拆 3-5 份拼手气（微信式随机拆分，先到先得，
    第一个点的未必拿最多；手气最佳开包结束后上战报）
  - 每人每局限抢一次；60 秒没抢完的份额退回当日池
  - 当日池 600 分（2026-11-06 拍板 240→600），发完即止，零点重置；池子记在 state.json（重启不丢）
  - 红包积分直接入账 pts，不占单人游戏 100 分共享预算
  - 手速对决保留不动：本模块是新增的官方玩法

触发挂在该有的地方：前端每 1-2 秒轮询 /api/state，state 处理器里顺手调
hb_tick()——和卧底超时、画猜收轮同一套惰性模式，无需后台线程。
"""
import random
import time
import uuid

from gq.auth import pass_id
from gq.playlog import log_play
from gq.points import add_report, pass_display, pass_record, st_inc
from gq.store import LOCK, load_state, save_state, today

POOL_DAILY = 600          # 当日全站红包总额度（2026-11-06 拍板 240 → 600，旋钮含义见 _open）
PER_HEAD = (8, 12)        # 单包总额 = 发包时刻在线人数 × 8~12 分（人少包小、人多包大）
PACKET_CAP = 120          # 单包上限：防满员开出天价包（单份被抢走 40+ 就失衡了）
PACKET_MIN = 20           # 开包门槛：当日池剩余不足这个数就不再开新包
PIECES = (3, 5)           # 每包拆 3-5 份
GRAB_WINDOW = 60.0        # 开包后 60 秒没抢完 → 剩余退回池子
ONLINE_WINDOW = 30.0      # 30 秒内有心跳算在线
MIN_ONLINE = 3            # 在线门槛（用户拍板：必须 >= 3）
INTERVAL = (8 * 60, 20 * 60)   # 两包之间的随机间隔

# 内存态（重启即清，无所谓）：心跳、当前红包、下次开包时间
ONLINE = {}               # pid -> last seen ts
PACKET = None             # {"id","ends_at","pieces","i","grabbed":{pid:[name,amt]}}
NEXT_AT = [None]          # 下次开包时间戳；None = 未排程
_POOL = None              # {"day","left"} 的内存镜像，懒加载自 state.json


def note_online(pid):
    """state 轮询捎带的心跳：30 秒窗口内的去重 pid 计在线。"""
    if not pid:
        return
    now = time.time()
    ONLINE[pid] = now
    for k in [k for k, v in ONLINE.items() if now - v > ONLINE_WINDOW * 4]:
        del ONLINE[k]


def online_count():
    now = time.time()
    return sum(1 for k, v in ONLINE.items()
               if not k.startswith("_") and now - v <= ONLINE_WINDOW)


def _pool(data):
    """当日池镜像：跨天重置；首次调用从 state 懒加载。"""
    global _POOL
    day = today()
    rec = data.get("hb") or {}
    if rec.get("day") != day:
        rec = {"day": day, "left": POOL_DAILY}
        data["hb"] = rec
    if _POOL is None or _POOL.get("day") != day:
        _POOL = dict(rec)
    return data["hb"]


def _split(total, n):
    """微信式拼手气：均值翻倍随机，先到先得但不保证大。"""
    pieces, rem = [], total
    for i in range(n - 1):
        left = n - i
        cap = rem - (left - 1)          # 给后面每份至少留 1 分
        mean = max(1, 2 * rem // left)  # 双均值：有惊喜有垫底
        amt = random.randint(1, max(1, min(cap, mean)))
        pieces.append(amt)
        rem -= amt
    pieces.append(rem)
    return pieces


def _open(data, now):
    """开一个红包：总额按**发包时刻在线人数**联动（2026-11-06 拍板），从当日池扣总额，
    拆份待抢；超时没抢完的由 _close 退回。

    POOL_DAILY 这个数的含义是「满员连续在线能烧几小时」的旋钮：600 ≈ 平均包 40 ×
    每 14 分钟一包 ≈ 4 小时烧完；间歇在线的日子自动铺满全天。想让清闲的工作日也全天
    有包只调这个数（800–1000），机制不动。emission 跟着注意力走 = 不惩罚蹲守的人。"""
    total = min(PACKET_CAP, online_count() * random.randint(*PER_HEAD))
    total = min(total, int(data["hb"]["left"]))   # 池里剩多少发多少，绝不超发
    pieces = _split(total, random.randint(*PIECES))
    global PACKET
    PACKET = {"id": uuid.uuid4().hex[:8], "opened": now, "ends_at": now + GRAB_WINDOW,
              "pieces": pieces, "i": 0, "grabbed": {}}
    data["hb"]["left"] = max(0, data["hb"]["left"] - total)
    NEXT_AT[0] = now + random.uniform(*INTERVAL)
    add_report(data, "官方红包开抢！{} 分拆 {} 份，手快有手慢无".format(total, len(pieces)))


def _close(data, reason):
    """收包：没抢完的份额退回当日池；手气最佳上战报。"""
    global PACKET
    p, PACKET = PACKET, None
    refund = sum(p["pieces"][p["i"]:])
    if reason == "timeout" and refund:
        rec = data["hb"]
        rec["left"] = min(POOL_DAILY, rec["left"] + refund)
    grabbed = p["grabbed"]
    if grabbed:
        best_pid, best = max(((pid, v) for pid, v in grabbed.items()),
                             key=lambda kv: kv[1][1])
        add_report(data, "红包手气最佳：{} 抢走 {} 分（{} 人抢了官方红包）".format(
            best[0], best[1], len(grabbed)))


def hb_tick(data, now=None):
    """/api/state 轮询捎带：该开就开、该收就收。返回是否有变更（调用方决定是否 save）。"""
    now = now or time.time()
    rec = _pool(data)
    changed = False
    global PACKET
    if PACKET and (now >= PACKET["ends_at"] or PACKET["i"] >= len(PACKET["pieces"])):
        _close(data, "timeout" if PACKET["i"] < len(PACKET["pieces"]) else "done")
        changed = True
    if NEXT_AT[0] is None:
        NEXT_AT[0] = now + random.uniform(*INTERVAL)
    if now >= NEXT_AT[0] and not PACKET:
        if online_count() >= MIN_ONLINE and rec["left"] >= PACKET_MIN:
            _open(data, now)
            changed = True
        else:
            # 条件不满足：往后顺延 1 分钟再试，别每秒空转
            NEXT_AT[0] = now + 60.0
    return changed


def grab(handler, payload):
    """抢红包：LOCK 内原子判定，先到先得。"""
    with LOCK:
        data = load_state()
        now = time.time()
        _pool(data)
        pid = pass_id(payload)
        if not pid:
            handler._json({"error": "带通行证才能抢红包"}, 403)
            return
        if not PACKET or now > PACKET["ends_at"]:
            handler._json({"error": "红包已经派完了，等下一轮"}, 410)
            return
        if pid in PACKET["grabbed"]:
            handler._json({"error": "这个红包你已经抢过了"}, 400)
            return
        amt = PACKET["pieces"][PACKET["i"]]
        PACKET["i"] += 1
        name = pass_display(data, pid)
        PACKET["grabbed"][pid] = [name, amt]
        rec = pass_record(data, pid)
        rec["pts"] += amt
        st_inc(rec, "hb_n")
        st_inc(rec, "hb_sum", amt)
        st = rec.setdefault("st", {})
        if st.get("hb_best") is None or amt > st["hb_best"]:
            st["hb_best"] = amt
        log_play("hb", pid, name, "grab", amt)
        taken = {k: list(v) for k, v in PACKET["grabbed"].items()}
        if PACKET["i"] >= len(PACKET["pieces"]):
            _close(data, "done")
        left = (len(PACKET["pieces"]) - PACKET["i"]) if PACKET else 0
        save_state(data)
        handler._json({"amt": amt, "left": left,
                       "list": [{"name": v[0], "amt": v[1]} for v in taken.values()],
                       "pts": rec.get("pts", 0)})


def public(data):
    """塞进 /api/state 响应的红包情报：活跃包的公开面 + 池子余量。"""
    now = time.time()
    rec = data.get("hb") or {}
    out = {"poolLeft": rec.get("left") if rec.get("day") == today() else POOL_DAILY,
           "online": online_count()}
    if PACKET and now <= PACKET["ends_at"]:
        out["active"] = {"id": PACKET["id"], "endsAt": int(PACKET["ends_at"] * 1000),
                         "total": sum(PACKET["pieces"]), "left": len(PACKET["pieces"]) - PACKET["i"],
                         "nPieces": len(PACKET["pieces"])}
    return out


def my_status(data, pid):
    """红包详情页用：我在当前包的状态 + 抢到的历史面。"""
    out = public(data)
    if PACKET and pid and pid in PACKET["grabbed"]:
        out["mine"] = PACKET["grabbed"][pid][1]
        out["list"] = [{"name": v[0], "amt": v[1]} for v in PACKET["grabbed"].values()]
    return out
