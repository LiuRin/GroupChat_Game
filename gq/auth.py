# -*- coding: utf-8 -*-
"""gq.auth -- 鉴权层（P0 重构步骤 2，从 app.py 原样搬出）

含：SECRET / 通行证签名（uuid + HMAC）、进站口令 gate（含爆破限流）、
账号密码哈希（PBKDF2）与登录失败锁定。
红线：改 SECRET = 全群通行证失效（积分/图鉴/绑定全断）。真值只配在
env（GQ_SECRET / GQ_ACCESS_CODE）或 gq/secrets_local.py（gitignored）里，
本文件与整个仓库里永远只有占位符。

最易踩：拿不到真值时回退到占位符 CHANGE_ME——gate 照常自洽（测试全绿）但等
于没有门，对外部署前必须配真值。改 SECRET 会让所有 sig 与 gate cookie 一起
失效，而改 ACCESS_CODE 不会。
"""
import hashlib
import hmac
import os
import re
import threading
import time

# ---------- secret resolution（开源脱敏三级回退） ----------
# 顺序：env GQ_SECRET/GQ_ACCESS_CODE → gq/secrets_local.py（gitignored，模板见
# gq/secrets_local.example.py，属性名与下面两个模块常量同名）→ 占位符 CHANGE_ME。
# 解析必须发生在本模块顶层、任何派生值（GATE_SIG/sign）之前；SECRET 属性必须
# 留在本模块——gq/games/farm.py、gq/games/rogue.py 直接 from gq.auth import SECRET。
PLACEHOLDER = "CHANGE_ME"


def _load_secret(env_name, attr_name):
    val = os.environ.get(env_name)
    if val:
        return val
    try:
        from . import secrets_local  # gitignored：仓库里永远没有这个文件
    except ImportError:
        pass
    else:
        val = getattr(secrets_local, attr_name, None)
        if val:
            return val
    return PLACEHOLDER


# pass: uuid + server HMAC signature; points/gacha/ownership all key off it.
# anonymous by default, optionally bound to an account (login) -- forging the pair requires this secret
SECRET = _load_secret("GQ_SECRET", "SECRET")

# accounts: password gates the pass, pbkdf2-only, classic simplified rules
# 迭代次数只写在这里、没有存进哈希串：改这个数 = 所有已存密码校验失败，要动只能配迁移
PBKDF2_ITERS = 60000
# 连续 AUTH_MAX_FAILS 次失败后锁 AUTH_LOCK 秒（300 = 5 分钟）
AUTH_MAX_FAILS = 8
AUTH_LOCK = 300
# 进程内内存表，重启清零；key 是小写账号 id
AUTH_FAILS = {}  # id_lower -> [fail count, locked-until ts]

# ---------- access gate ----------
# the link goes out as ip:port in a group chat; port scanners WILL find it within
# days. one shared invite code keeps randoms out: no cookie -> a stock-looking
# 401 on EVERY path (page or api), correct ?k=CODE in the link -> signed 30-day
# cookie. there is no "enter passcode" page on purpose: it would advertise that
# a secret exists and invite guessing. brute-force throttling: see GATE_FAIL_*
# below. configure the real value (GQ_ACCESS_CODE env or gq/secrets_local.py)
# and restart before deploying; the committed default is only the placeholder.
ACCESS_CODE = _load_secret("GQ_ACCESS_CODE", "ACCESS_CODE")
# 由 SECRET 派生的**静态**签名（不含用户/时间）：30 天有效期只写在 Set-Cookie 的 Max-Age
# 上，服务端并不校验过期；所以换 ACCESS_CODE 作废不了已发出的 cookie，要作废得换 SECRET
# 或改 b"gate-v1" 这个版本串。
GATE_SIG = hmac.new(SECRET.encode(), b"gate-v1", hashlib.sha256).hexdigest()[:32]

# I-11 护栏（2026-11-06 用户拍板）：注册名额上限 50。满员后新注册拒绝，
# 匿名（无有效通行证签名的请求）也不能再玩/加分——小号互倒分的收益被
# 「总账号数有硬顶」锁死，正常群规模（当前个位数注册）永远碰不到这个数。
REG_CAP = 50

# brute-force throttle for ?k= guessing: per-IP counter of wrong codes. after
# GATE_FAIL_LIMIT wrong tries within GATE_FAIL_WINDOW seconds, the k parameter
# is ignored entirely for the rest of the window. responses stay byte-identical
# to "no code at all", so a prober cannot tell a wrong guess from a throttled
# one from "there is no k here". legit users get the code from the group chat
# and will not come near the limit; the lockout also swallows the CORRECT code
# until the window resets (cost of keeping the responses indistinguishable).
GATE_FAIL_LIMIT = 30
GATE_FAIL_WINDOW = 600.0
_GATE_FAILS = {}  # ip -> [wrong_count, window_start (time.monotonic)]
# 独立细粒度锁：只在 gate 判断里用，不碰 store 的 state 主锁，避免和业务事务互相阻塞
_GATE_FAILS_LOCK = threading.Lock()


def gate_throttled(ip):
    """该 IP 是否已被限流。读完顺手清理过期窗口（读操作带副作用，但仍是幂等的）。"""
    now = time.monotonic()
    with _GATE_FAILS_LOCK:
        rec = _GATE_FAILS.get(ip)
        if not rec:
            return False
        if now - rec[1] >= GATE_FAIL_WINDOW:
            _GATE_FAILS.pop(ip, None)
            return False
        return rec[0] >= GATE_FAIL_LIMIT


def gate_note_fail(ip):
    """记一次错误口令：窗口内累加、跨窗口重新计数；表超 4096 条时顺手清过期项。

    4096 不是业务阈值，纯粹是「别让扫描器把内存撑爆」的软上限。
    """
    now = time.monotonic()
    with _GATE_FAILS_LOCK:
        rec = _GATE_FAILS.get(ip)
        if rec and now - rec[1] < GATE_FAIL_WINDOW:
            rec[0] += 1
        else:
            _GATE_FAILS[ip] = [1, now]
        if len(_GATE_FAILS) > 4096:  # opportunistic sweep: scanner IPs must not grow this forever
            for key, (_, t0) in list(_GATE_FAILS.items()):
                if now - t0 >= GATE_FAIL_WINDOW:
                    _GATE_FAILS.pop(key, None)


def gate_note_ok(ip):
    """口令对了就清掉该 IP 的失败计数——限流只针对连续爆破，不惩罚偶尔手抖。"""
    with _GATE_FAILS_LOCK:
        _GATE_FAILS.pop(ip, None)


def gate_cookie_ok(header_value):
    """从 Cookie 头里挑出 `gq_gate` 做常量时间比较；没有或不匹配一律 False（不区分原因）。"""
    for part in (header_value or "").split(";"):
        if "=" in part:
            name, val = part.split("=", 1)
            if name.strip() == "gq_gate":
                return hmac.compare_digest(val.strip(), GATE_SIG)
    return False


def sign(pid):
    """通行证签名 = HMAC-SHA256(SECRET, pid) 前 32 位 hex（128 bit，够用又短）。"""
    return hmac.new(SECRET.encode(), pid.encode(), hashlib.sha256).hexdigest()[:32]


def pass_id(payload):
    """校验 payload 里的 `pass`+`sig` 对：通过返回 pid，否则 None（= 匿名）。

    全站「要不要记分/写档案」都以这个 None 为分界；服务端不签发 pid，只验签。
    """
    pid = str(payload.get("pass", ""))
    sig = str(payload.get("sig", ""))
    if not pid or not sig or not hmac.compare_digest(sig, sign(pid)):
        return None
    return pid


def valid_uid(uid):
    """账号名规则：3–16 位字母/数字/下划线（注册与登录共用，改了会让老账号登不进来）。"""
    return re.match(r"^[A-Za-z0-9_]{3,16}$", uid) is not None


def hash_pw(password, salt_hex):
    """PBKDF2-HMAC-SHA256 派生密码哈希（salt 以 hex 字符串进出，返回 hex）。

    只算哈希、不比对：调用方拿同一组参数重算后自己比。
    """
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                               bytes.fromhex(salt_hex), PBKDF2_ITERS).hex()
