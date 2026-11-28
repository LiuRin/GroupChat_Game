# -*- coding: utf-8 -*-
"""flags_tests.py -- 维护开关在线化（data/flags.json）回归（2026-11-16）

两组：
  A. 进程内单元：gq.flags 的 mtime 缓存 / 节流 / 坏文件兜底 / 脏条目丢弃；
  B. 真实子进程：起隔离实例（GQ_STATE/GQ_PLAYLOG/GQ_FLAGS_PATH 全指临时目录，
     PORT=8896），**服务运行中**跑 ops.py maint mj on/off（不停服）——
     /api/mj/create 503→200、/api/flags 跟随、单人玩法（mines/rogue）不受影响、
     flags.json 写坏服务不崩按无维护处理；另起一个带旧 state.maintenance 的实例
     （PORT=8897）验证启动迁移（on 项搬进 flags、state.maintenance 清空）。

全程不碰真实 state.json / data/flags.json（GQ_FLAGS_PATH 指临时副本）。
跑法：python tests/flags_tests.py   全绿退出码 0。
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import http.cookiejar

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# GQ_FLAGS_PATH 必须赶在 import gq.flags 之前设好（flags.py 在 import 期读环境变量）
TMP = tempfile.mkdtemp(prefix="flags_test_")
os.environ["GQ_FLAGS_PATH"] = os.path.join(TMP, "flags.json")
os.environ["GQ_STATE"] = os.path.join(TMP, "state.json")     # 防御：本进程不碰真 state
os.environ["GQ_PLAYLOG"] = os.path.join(TMP, "plays.db")

from gq import flags  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS %s" % name)
    else:
        FAIL += 1
        print("FAIL %s %s" % (name, detail))


def write_flags(obj):
    with open(flags.FLAGS_PATH, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


def poke():
    """重置 1 秒节流戳（测试专用）。"""
    flags._cache["last"] = 0.0
    return flags.load_flags()


# ---------- A. 进程内单元 ----------

if os.path.exists(flags.FLAGS_PATH):
    os.remove(flags.FLAGS_PATH)
d = poke()
check("A1 文件缺失 → 空配置不抛", d == {"maintenance": {}, "features": {}})
check("A2 缺失时 is_maint=False", flags.is_maint("mj") is False)

with open(flags.FLAGS_PATH, "w", encoding="utf-8") as f:
    f.write("{oops 坏 JSON")
d = poke()
check("A3 坏 JSON → 空配置不抛", d == {"maintenance": {}, "features": {}})

write_flags({"maintenance": {"mj": {"on": True, "reason": "检修"},
                             "bad": "不是dict", 123: {"on": True}},
             "features": {"shop": True},
             "junk_top": 1})
d = poke()
check("A4 合法配置读出 + 键归一（123→'123'）",
      d["maintenance"].get("mj", {}).get("reason") == "检修"
      and d["maintenance"].get("123", {}).get("on") is True)
check("A5 非 dict 条目/顶层脏键丢弃", "bad" not in d["maintenance"] and "junk_top" not in d)
check("A6 features 透传", d["features"].get("shop") is True)
check("A7 is_maint/reason", flags.is_maint("mj") is True and flags.reason("mj") == "检修")

write_flags({"maintenance": {"ddz": {"on": True}}})
poke()
check("A8 reason 缺省文案（与旧 state 口径一致）", flags.reason("ddz") == "维护中，稍后再来")

# 节流：1 秒窗口内的第二次调用是 no-op
write_flags({"maintenance": {"mj": {"on": True, "reason": "节流窗口不应生效"}}})
d = flags.load_flags()
check("A9 1 秒节流生效（no-op）", d["maintenance"].get("mj") is None or
      d["maintenance"].get("mj", {}).get("reason") != "节流窗口不应生效")
d = poke()
check("A10 过节流后读到新配置", d["maintenance"]["mj"]["reason"] == "节流窗口不应生效")

# ---------- B. 真实子进程：隔离实例 + 运行中 ops.py maint ----------

from gq.auth import ACCESS_CODE as CODE   # 口令同源：测试进程与子进程走同一套三级回退
PORT1 = 8896


def serve(port, state_path, flags_path, extra_env=None):
    env = dict(os.environ, GQ_STATE=state_path, GQ_PLAYLOG=os.path.join(TMP, "p%d.db" % port),
               GQ_FLAGS_PATH=flags_path, PORT=str(port), PYTHONIOENCODING="utf-8")
    if extra_env:
        env.update(extra_env)
    return subprocess.Popen([sys.executable, "app.py"], cwd=ROOT, env=env)


def wait_up(port):
    for _ in range(40):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=2)
            return
        except urllib.error.HTTPError:
            return    # 401 = 服务已起
        except OSError:
            time.sleep(0.25)


def make_opener(port):
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    state = {"jar": cj}

    def req(path, payload=None):
        url = "http://127.0.0.1:%d%s" % (port, path)
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        r = urllib.request.Request(url, data=data,
                                   headers={"Content-Type": "application/json"} if payload is not None else {})
        try:
            with opener.open(r, timeout=10) as resp:
                body = resp.read().decode("utf-8")
                try:
                    return resp.status, json.loads(body)
                except ValueError:
                    return resp.status, body
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8")
            try:
                return e.code, json.loads(body)
            except ValueError:
                return e.code, body

    def gate():
        req("/?k=" + CODE)     # 303 + Set-Cookie，cookiejar 自动收
    return req, gate, state


def ops_run(cmd, *args, flags_path, state_path):
    """真实 ops.py 子进程：服务运行中在线改 flags（不停服）。cmd 可换 active 等只读命令。"""
    env = dict(os.environ, GQ_FLAGS_PATH=flags_path, GQ_STATE=state_path,
               GQ_PLAYLOG=os.path.join(TMP, "ops.db"), PYTHONIOENCODING="utf-8")
    # 中文 Windows 下 text=True 会按 GBK 解码子进程的 UTF-8 输出（ops 打印中文），
    # 必须显式指定 encoding，否则 B4/B9/B14 会因 UnicodeDecodeError 假失败。
    p = subprocess.run([sys.executable, "ops.py", cmd] + list(args),
                       cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def ops_maint(*args, flags_path, state_path):
    return ops_run("maint", *args, flags_path=flags_path, state_path=state_path)


F1 = os.path.join(TMP, "flags.json")
S1 = os.path.join(TMP, "live-state.json")
if os.path.exists(F1):
    os.remove(F1)

proc1 = serve(PORT1, S1, F1, extra_env={"GQ_ROGUE_GATE": "0"})
req, gate, _ = make_opener(PORT1)
try:
    wait_up(PORT1)
    gate()
    st, fl = req("/api/flags")
    check("B1 GET /api/flags 过 gate 可访问、初始空", st == 200 and fl == {"maintenance": {}, "features": {}},
          "st=%s body=%s" % (st, json.dumps(fl, ensure_ascii=False)[:120]))

    st, reg = req("/api/auth/register",
                  {"id": "flags_t", "password": "test123456", "name": "维护验收"})
    check("B3 注册拿到 pass", st == 200 and reg.get("pass"))
    pass_sig = {"pass": reg["pass"], "sig": reg["sig"]}

    st, out = req("/api/mj/create", dict(pass_sig, name="甲"))
    mj_room, mj_tok = out.get("room"), out.get("token")
    check("B2 基线：mj 可正常开局", st == 200 and mj_room, "st=%s" % st)

    rc, outp = ops_maint("mj", "on", "引擎检修", flags_path=F1, state_path=S1)
    check("B4 运行中 ops maint on 成功（不停服）", rc == 0 and "维护中" in outp,
          "rc=%s out=%s" % (rc, outp[-200:]))

    time.sleep(1.3)   # 过 1 秒 mtime 节流
    st, out = req("/api/mj/create", dict(pass_sig, name="乙"))
    check("B5 不停服：mj 立即 503 且带原因", st == 503 and out.get("maintenance") is True
          and out.get("error") == "引擎检修", "st=%s body=%s" % (st, json.dumps(out, ensure_ascii=False)[:120]))
    st, fl = req("/api/flags")
    check("B6 /api/flags 显示 mj on", fl.get("maintenance", {}).get("mj", {}).get("on") is True)

    st, out = req("/api/mines/new", dict(pass_sig, diff="beg"))
    check("B7 单人玩法不受影响：mines 开局 200", st == 200 and out.get("token"), "st=%s" % st)
    st, out = req("/api/rogue/new", pass_sig)
    check("B8 单人玩法不受影响：rogue 开局 200", st == 200 and out.get("token"), "st=%s" % st)

    rc, outp = ops_maint("mj", "off", flags_path=F1, state_path=S1)
    check("B9 运行中 ops maint off 成功", rc == 0 and "维护结束" in outp, "rc=%s out=%s" % (rc, outp[-200:]))
    time.sleep(1.3)
    st, out = req("/api/mj/create", dict(pass_sig, name="丙"))
    check("B10 off 后 mj 恢复 200", st == 200 and out.get("room"), "st=%s" % st)

    with open(F1, "w", encoding="utf-8") as f:
        f.write("[[[" + "坏 JSON")
    time.sleep(1.3)
    st, fl = req("/api/flags")
    check("B11 flags 写坏 → /api/flags 空配置 200", st == 200 and fl == {"maintenance": {}, "features": {}})
    st, out = req("/api/mj/create", dict(pass_sig, name="丁"))
    check("B12 flags 写坏 → 按无维护处理（mj 200）", st == 200, "st=%s" % st)
    st, _ = req("/api/gate/code")
    check("B13 flags 写坏 → 服务还活着", st == 200)

    rc, outp = ops_maint("list", flags_path=F1, state_path=S1)
    check("B14 maint list 兼容（坏文件按空列出）", rc == 0 and "无维护中的游戏" in outp,
          "rc=%s out=%s" % (rc, outp[-120:]))

    # D) entry 模式（计划更新）：只拦进入/开新局，进行中的局可打完
    rc, outp = ops_maint("mj", "on", "热更窗口", flags_path=F1, state_path=S1)
    check("D1 entry 模式 on 成功（默认，不 --hard）",
          rc == 0 and "只拦进入" in outp, "rc=%s out=%s" % (rc, outp[-160:]))
    time.sleep(1.3)
    st, out = req("/api/mj/create", dict(pass_sig, name="戊"))
    check("D2 entry 下新局入口 503",
          st == 503 and out.get("maintenance") is True and out.get("error") == "热更窗口",
          "st=%s body=%s" % (st, json.dumps(out, ensure_ascii=False)[:120]))
    st, out = req("/api/mj/state?room=%s&token=%s" % (mj_room, mj_tok))
    check("D3 entry 下进行中局 state 放行 200",
          st == 200 and isinstance(out.get("state"), dict), "st=%s" % st)
    st, out = req("/api/mj/discard", dict(pass_sig, room=mj_room, token=mj_tok, tile=0))
    check("D4 entry 下局内动作不被 503（落到业务校验）",
          st != 503, "st=%s body=%s" % (st, json.dumps(out, ensure_ascii=False)[:120]))

    rc, outp = ops_maint("mj", "on", "--hard", "紧急止血", flags_path=F1, state_path=S1)
    time.sleep(1.3)
    st, out = req("/api/mj/state?room=%s&token=%s" % (mj_room, mj_tok))
    check("D5 --hard 覆盖：进行中 state 也 503",
          st == 503 and out.get("error") == "紧急止血", "st=%s" % st)

    rc, outp = ops_maint("mj", "off", flags_path=F1, state_path=S1)
    time.sleep(1.3)
    st, out = req("/api/mj/create", dict(pass_sig, name="己"))
    check("D6 off 后恢复 200", st == 200 and out.get("room"), "st=%s" % st)

    rc, outp = ops_run("active", flags_path=F1, state_path=S1)
    check("D7 ops active 列出进行中的局（等局结束用）",
          rc == 0 and "mj" in outp, "rc=%s out=%s" % (rc, outp[-200:]))
finally:
    proc1.terminate()
    try:
        proc1.wait(timeout=10)
    except Exception:
        proc1.kill()

# 迁移：旧 state.maintenance → flags.json（启动时一次，持独占锁后无并发）
PORT2 = 8897
S2 = os.path.join(TMP, "old-state.json")
F2 = os.path.join(TMP, "flags2.json")
with open(S2, "w", encoding="utf-8") as f:
    json.dump({"maintenance": {"gomoku": {"on": True, "reason": "旧数据迁移"}}}, f)

proc2 = serve(PORT2, S2, F2)
req2, gate2, _ = make_opener(PORT2)
try:
    wait_up(PORT2)
    gate2()
    st, out = req2("/api/gomoku/state")
    check("C1 迁移生效：旧 state 的维护项继续 503",
          st == 503 and out.get("error") == "旧数据迁移", "st=%s body=%s" % (st, json.dumps(out, ensure_ascii=False)[:120]))
    st, fl = req2("/api/flags")
    check("C2 迁移后 /api/flags 显示 gomoku on",
          fl.get("maintenance", {}).get("gomoku", {}).get("on") is True and
          fl["maintenance"]["gomoku"]["reason"] == "旧数据迁移")
    st2 = json.load(open(S2, encoding="utf-8"))
    check("C3 state.maintenance 已清空", st2.get("maintenance") == {},
          "maintenance=%s" % json.dumps(st2.get("maintenance"), ensure_ascii=False))
    check("C4 flags.json 已生成", os.path.exists(F2))
finally:
    proc2.terminate()
    try:
        proc2.wait(timeout=10)
    except Exception:
        proc2.kill()

print("\n%d/%d PASS" % (PASS, PASS + FAIL))
sys.exit(1 if FAIL else 0)
