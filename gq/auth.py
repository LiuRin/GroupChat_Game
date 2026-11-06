# -*- coding: utf-8 -*-
"""gq.auth -- 鉴权层（P0 重构步骤 2，从 app.py 原样搬出）

含：SECRET / 通行证签名（uuid + HMAC）、进站口令 gate（含爆破限流）、
账号密码哈希（PBKDF2）与登录失败锁定。
红线：改 SECRET = 全群通行证失效（积分/图鉴/绑定全断）；ACCESS_CODE 部署前必须换。
"""
import hashlib
import hmac
import re
import threading
import time

# pass: uuid + server HMAC signature; points/gacha/ownership all key off it.
# anonymous by default, optionally bound to an account (login) -- forging the pair requires this secret
SECRET = "gq-30d-20261104"

# accounts: password gates the pass, pbkdf2-only, classic simplified rules
PBKDF2_ITERS = 60000
AUTH_MAX_FAILS = 8
AUTH_LOCK = 300
AUTH_FAILS = {}  # id_lower -> [fail count, locked-until ts]

# ---------- access gate ----------
# the link goes out as ip:port in a group chat; port scanners WILL find it within
# days. one shared invite code keeps randoms out: no cookie -> a stock-looking
# 401 on EVERY path (page or api), correct ?k=CODE in the link -> signed 30-day
# cookie. there is no "enter passcode" page on purpose: it would advertise that
# a secret exists and invite guessing. brute-force throttling: see GATE_FAIL_*
# below. change ACCESS_CODE (and restart) before deploying.
ACCESS_CODE = "gq-59782950608fc70f"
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
_GATE_FAILS_LOCK = threading.Lock()


def gate_throttled(ip):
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
    with _GATE_FAILS_LOCK:
        _GATE_FAILS.pop(ip, None)


def gate_cookie_ok(header_value):
    for part in (header_value or "").split(";"):
        if "=" in part:
            name, val = part.split("=", 1)
            if name.strip() == "gq_gate":
                return hmac.compare_digest(val.strip(), GATE_SIG)
    return False


def sign(pid):
    return hmac.new(SECRET.encode(), pid.encode(), hashlib.sha256).hexdigest()[:32]


def pass_id(payload):
    pid = str(payload.get("pass", ""))
    sig = str(payload.get("sig", ""))
    if not pid or not sig or not hmac.compare_digest(sig, sign(pid)):
        return None
    return pid


def valid_uid(uid):
    return re.match(r"^[A-Za-z0-9_]{3,16}$", uid) is not None


def hash_pw(password, salt_hex):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                               bytes.fromhex(salt_hex), PBKDF2_ITERS).hex()
