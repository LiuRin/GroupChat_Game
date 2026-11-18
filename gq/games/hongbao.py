# -*- coding: utf-8 -*-
"""gq.games.hongbao -- 官方红包（全站多人，惰性触发；2026-11-05 用户拍板）

规则：
  - 在线 >= 3 人（30 秒心跳窗口）时，随机 8-20 分钟自动开一局
  - 单包总额 = 发包时刻在线人数 × 8~12 分（上限 120），拆 3-5 份拼手气
    （微信式随机拆分，先到先得，第一个点的未必拿最多；手气最佳开包结束后上战报）
  - **抢红包必须注册账号**（2026-11-07 拍板）：匿名通行证只能看不能抢，堵「换 pid 在同一包多抢」
  - 每人每局限抢一次；60 秒没抢完的份额退回当日池
  - 当日池 1500 分（2026-11-06 拍板 240→600；2026-11-18 拍板 600→1500：关服前冲表情包图鉴），
    发完即止，零点重置；池子记在 state.json（重启不丢）
  - 红包积分直接入账 pts，不占单人游戏 100 分共享预算
  - 手速对决保留不动：本模块是新增的官方玩法

触发挂在该有的地方：前端每 1-2 秒轮询 /api/state，state 处理器里顺手调
hb_tick()——和卧底超时、画猜收轮同一套惰性模式，无需后台线程。
"""
import os
import random
import time
import uuid

from gq.auth import pass_id
from gq.playlog import log_play
from gq.points import add_report, grant_repeat, pass_display, pass_record, soft_amount, st_inc
from gq.store import LOCK, load_state, save_state, today

POOL_DAILY = 1500         # 当日全站红包总额度（2026-11-06 拍板 240 → 600；
                          # 2026-11-18 用户拍板 600 → 1500：关服前 16 天冲表情包图鉴，旋钮含义见 _open）
PER_HEAD = (8, 12)        # 单包总额 = 发包时刻在线人数 × 8~12 分（人少包小、人多包大）
PACKET_CAP = 120          # 单包上限：防满员开出天价包（单份被抢走 40+ 就失衡了）
PACKET_MIN = 20           # 开包门槛：当日池剩余不足这个数就不再开新包
PIECES = (3, 5)           # 每包拆 3-5 份
GRAB_WINDOW = 60.0        # 开包后 60 秒没抢完 → 剩余退回池子
ONLINE_WINDOW = 30.0      # 30 秒内有心跳算在线
MIN_ONLINE = 3            # 在线门槛（用户拍板：必须 >= 3）
INTERVAL = ((0.0, 0.0) if os.environ.get("GQ_HB_FAST") else (8 * 60, 20 * 60))
                               # 这两个数和 POOL_DAILY / PER_HEAD 是一套旋钮：期望 14 分钟一包、
                               # 平均包 40 分左右 → 600 分约 4 小时烧完（详见 _open 的说明）
                               # GQ_HB_FAST 只给真实 HTTP 测试用（把间隔压成 0），生产不要设

# 内存态（重启即清，无所谓）：心跳、当前红包、下次开包时间
# 重启的实际代价：PACKET 丢 → 没抢完的份额不会退回（池子在 _open 时已扣），最多蒸发一包；
# NEXT_AT 丢 → 重新随机排程；ONLINE 丢 → 在线数短暂回落为 0。别为这些加持久化。
ONLINE = {}               # pid -> last seen ts
PACKET = None             # {"id","ends_at","pieces","i","grabbed":{pid:[name,amt]}}
# 用单元素 list 装标量：_open / hb_tick 里就地改 NEXT_AT[0]，不必每处写 global
# （PACKET 是给整个 dict 换引用，所以那个仍然要 global）
NEXT_AT = [None]          # 下次开包时间戳；None = 未排程
_POOL = None              # {"day","left"} 的内存镜像，懒加载自 state.json
                          # 注意它只是镜像，从不参与记账：扣/退都直接改 data["hb"]["left"]，
                          # 所以镜像过期也不会导致超发


def note_online(pid):
    """state 轮询捎带的心跳：30 秒窗口内的去重 pid 计在线。"""
    if not pid:
        return
    now = time.time()
    ONLINE[pid] = now
    # 清扫窗口放到判定窗口的 4 倍（120s）：给 30s 边界上抖动的 pid 留余量，免得反复进出；
    # 真正的「算不算在线」仍然只认 ONLINE_WINDOW（见 online_count）
    for k in [k for k, v in ONLINE.items() if now - v > ONLINE_WINDOW * 4]:
        del ONLINE[k]


def online_count():
    """当前在线人数：30 秒内有心跳的 pid 去重计数（发包规模就按它算）。

    `_` 开头的键是保留位（非玩家用途），不参与计数。
    """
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
        # 均值取「剩余公平值的 2 倍」：前几份容易偏大、末份兜底，这就是「拼手气」的手感来源，
        # 也是「第一个点的人未必拿最多」的原因
        mean = max(1, 2 * rem // left)  # 双均值：有惊喜有垫底
        amt = random.randint(1, max(1, min(cap, mean)))
        pieces.append(amt)
        rem -= amt
    pieces.append(rem)
    return pieces


def _open(data, now):
    """开一个红包：总额按**发包时刻在线人数**联动（2026-11-06 拍板），从当日池扣总额，
    拆份待抢；超时没抢完的由 _close 退回。

    R2（2026-11-08）：当日池只作阈值——池余量不足一包（PACKET_MIN）时不再「到点归零」，
    而是照常开包、每份金额经 soft_amount 乘 0.3 向下取整（可能为 0），且不再从池里扣。

    POOL_DAILY 这个数的含义是「满员连续在线能烧几小时」的旋钮：1500 ≈ 平均包 40 ×
    每 14 分钟一包 ≈ 9 小时烧完；间歇在线的日子自动铺满全天。想让清闲的工作日也全天
    有包只调这个数，机制不动。emission 跟着注意力走 = 不惩罚蹲守的人。

    2026-11-18：600 → 1500（用户拍板）。只抬当日总量上限，PER_HEAD / PACKET_CAP /
    拆份规则一律不动——单包规模和拼手气手感不变，只是池子从 ~4 小时烧完变成 ~9 小时。"""
    nominal = min(PACKET_CAP, online_count() * random.randint(*PER_HEAD))
    left = int(data["hb"]["left"])
    over = left < PACKET_MIN
    if over:
        total = nominal                       # 阈值后：名义照算，不从见底的池里扣
    else:
        total = min(nominal, left)            # 池里剩多少发多少，绝不超发
        data["hb"]["left"] = max(0, left - total)
    pieces = _split(total, random.randint(*PIECES))
    nominal = list(pieces)
    if over:
        pieces = [soft_amount(x) for x in pieces]
        total = sum(pieces)
    global PACKET
    PACKET = {"id": uuid.uuid4().hex[:8], "opened": now, "ends_at": now + GRAB_WINDOW,
              "pieces": pieces, "nominal": nominal, "i": 0, "grabbed": {}, "decayed": over}
    NEXT_AT[0] = now + random.uniform(*INTERVAL)
    add_report(data, "官方红包开抢！{} 分拆 {} 份，手快有手慢无".format(total, len(pieces)))


def _close(data, reason):
    """收包：没抢完的份额退回当日池；手气最佳上战报。"""
    global PACKET
    p, PACKET = PACKET, None
    refund = sum(p["pieces"][p["i"]:])
    # 「抢完」（done）时 i 已走到末尾，refund 必然是 0——所以这里只判 timeout 不是漏写。
    # R2：降速包没有从池里扣过，超时也不能退（否则池会被凭空撑大）。
    if reason == "timeout" and refund and not p.get("decayed"):
        rec = data["hb"]
        # 退款封顶 POOL_DAILY：跨天重置与退款同时发生时不至于把池子撑破
        rec["left"] = min(POOL_DAILY, rec["left"] + refund)
    grabbed = p["grabbed"]
    if grabbed:
        # grabbed 的值是 [name, amt]，取最大要按索引 1（金额）比，别按整个 list 比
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
    # 两个收包条件：到点超时、份额抢完。抢完通常已在 grab 里收过，这里一并兜住，
    # 免得空包一直挂到超时（前端会看到一个 0 份额的「进行中」红包）
    if PACKET and (now >= PACKET["ends_at"] or PACKET["i"] >= len(PACKET["pieces"])):
        _close(data, "timeout" if PACKET["i"] < len(PACKET["pieces"]) else "done")
        changed = True
    # 首次 tick 只排程不开包：给第一次轮询一个完整的随机间隔，避免服务一启动就弹包
    if NEXT_AT[0] is None:
        NEXT_AT[0] = now + random.uniform(*INTERVAL)
    if now >= NEXT_AT[0] and not PACKET:
        # R2：池余量不再是开包硬门槛——不足一包时照常开，_open 里按 0.3 折算
        if online_count() >= MIN_ONLINE:
            _open(data, now)
            changed = True
        else:
            # 条件不满足：往后顺延 1 分钟再试，别每秒空转
            # 顺延而不是重抽 INTERVAL——否则一次低峰错过就要再干等 8-20 分钟
            # GQ_HB_FAST 下顺延也为 0，真实 HTTP 测试才能在几秒内凑够在线人数
            NEXT_AT[0] = now + (0.0 if os.environ.get("GQ_HB_FAST") else 60.0)
    return changed


def grab(handler, payload):
    """抢红包：LOCK 内原子判定，先到先得。"""
    # 判定重复 / 扣份额 / 加 pts / 收包必须同一把锁，否则两个人能拿到同一份
    with LOCK:
        data = load_state()
        now = time.time()
        _pool(data)
        pid = pass_id(payload)
        if not PACKET or now > PACKET["ends_at"]:
            handler._json({"error": "红包已经派完了，等下一轮"}, 410)
            return
        if pid in PACKET["grabbed"]:
            handler._json({"error": "这个红包你已经抢过了"}, 400)
            return
        # 份额是开包时就算好的定长数组，按下标顺序发：这就是「先到先得、金额不重算」的实现。
        # R1 已由统一门禁保证 pid 是注册账号；R2 的 0.3 已在开包时折算进 pieces。
        amt = PACKET["pieces"][PACKET["i"]]
        nominal = PACKET.get("nominal", PACKET["pieces"])[PACKET["i"]]
        PACKET["i"] += 1
        name = pass_display(data, pid)
        PACKET["grabbed"][pid] = [name, amt]
        # 红包直加 pts 的唯一入口：by_curve=False（在场奖励不进曲线），匿名/越阈拦截都在里面
        grant_repeat(data, pid, amt, by_curve=False)
        rec = pass_record(data, pid)
        st_inc(rec, "hb_n")
        st_inc(rec, "hb_sum", amt)
        st = rec.setdefault("st", {})
        if st.get("hb_best") is None or amt > st["hb_best"]:
            st["hb_best"] = amt
        log_play("hb", pid, name, "grab", amt)
        # 必须在 _close 之前深拷贝名单：下面抢完就会把 PACKET 置 None，回包时已经读不到
        taken = {k: list(v) for k, v in PACKET["grabbed"].items()}
        decayed = bool(PACKET.get("decayed"))
        if PACKET["i"] >= len(PACKET["pieces"]):
            _close(data, "done")
        left = (len(PACKET["pieces"]) - PACKET["i"]) if PACKET else 0
        save_state(data)
        handler._json({"amt": amt, "nominal": nominal, "decayed": decayed, "left": left,
                       "list": [{"name": v[0], "amt": v[1]} for v in taken.values()],
                       "pts": rec.get("pts", 0)})


def public(data):
    """塞进 /api/state 响应的红包情报：活跃包的公开面 + 池子余量。"""
    now = time.time()
    rec = data.get("hb") or {}
    # 跨天了但 tick 还没跑过时，poolLeft 直接按满额展示——只是给前端看的预估，
    # 真正的重置在 _pool 里做
    out = {"poolLeft": rec.get("left") if rec.get("day") == today() else POOL_DAILY,
           "online": online_count()}
    if PACKET and now <= PACKET["ends_at"]:
        out["active"] = {"id": PACKET["id"], "endsAt": int(PACKET["ends_at"] * 1000),
                         "total": sum(PACKET["pieces"]), "left": len(PACKET["pieces"]) - PACKET["i"],
                         "nPieces": len(PACKET["pieces"]), "decayed": bool(PACKET.get("decayed"))}
    return out


def my_status(data, pid):
    """红包详情页用：我在当前包的状态 + 抢到的历史面。"""
    out = public(data)
    if PACKET and pid and pid in PACKET["grabbed"]:
        out["mine"] = PACKET["grabbed"][pid][1]
        out["list"] = [{"name": v[0], "amt": v[1]} for v in PACKET["grabbed"].values()]
    return out
