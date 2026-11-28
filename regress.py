# -*- coding: utf-8 -*-
"""regress.py -- 接口回归基线工具（P0 重构的安全网）

用法：
    python regress.py --save            # 在当前代码上生成基线 regress_baseline.json
    python regress.py --check           # 对照基线跑一遍，有任何漂移报错退出码 1
    python regress.py --save --force    # 基线已存在时强制覆盖

原理：复制 app.py + data/ + index.html + stickers/ + vendor/ 到 _tmp_regress/
隔离实例（RULES 第 5 条，绝不碰真 state.json），按固定顺序打全部接口，
记录 (方法, 路径, 状态码, body 形状)。body 形状 = 递归结构 + 掩码
（数字→N、长字符串→long），所以随机 token / 房间号 / 时间戳不影响对比。

重构期间任何一步之后跑 --check 全对，就说明行为零漂移。
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import http.cookiejar

ROOT = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("REGRESS_PORT", "0"))  # 默认随机空闲端口：防上一次运行遗留的
                                                  # 僵尸实例截胡健康检查（2026-11-06 实案：
                                                  # 固定端口 + 进程被硬杀漏收尸 → 连续三次
                                                  # baseline 全打在旧进程的累积状态上）
BASE = "http://127.0.0.1:%d" % PORT
TMP = os.path.join(ROOT, "_tmp_regress")
BASELINE = os.path.join(ROOT, "regress_baseline.json")
TIMEOUT = 8.0

COPY_FILES = ["app.py", "index.html", "data/rogue_jokers.json", "data/rogue_vouchers.json",
              "data/rogue_stakes.json", "data/rogue_packs.json", "data/rogue_challenges.json",
              "data/rogue_cc.json", "data/rogue_items.json"]
COPY_DIRS = ["data", "stickers", "vendor", "gq", "mahjong", "js"]

# 与代码同步的接口清单（GET/POST 都会对每个路径各打一发，打错方法的落
# 默认分支也是确定性响应，照样进基线，不影响对比）
API_PATHS = [
    "/api/gate/code", "/api/state", "/api/board", "/api/scores", "/api/stickers",
    "/api/gomoku/state", "/api/duel/state", "/api/spy/state", "/api/draw/state",
    "/api/leaderboard", "/api/reports", "/api/pass/profile", "/api/pass/pub",
    "/api/rooms", "/api/hb/status",
    "/api/hide", "/api/message", "/api/comment", "/api/message/edit",
    "/api/message/del", "/api/message/like", "/api/comment/edit", "/api/comment/del",
    "/api/reaction/start", "/api/reaction", "/api/auth/register", "/api/auth/login",
    "/api/auth/profile", "/api/auth/password",
    "/api/pass/boot", "/api/pass/appearance", "/api/quiz/done", "/api/gacha/draw",
    "/api/gacha/pools",
    "/api/gomoku/create", "/api/gomoku/join", "/api/gomoku/move", "/api/gomoku/rematch",
    "/api/gomoku/swap", "/api/gomoku/resign",
    "/api/gomoku/leave", "/api/gomoku/chat", "/api/gomoku/takeover", "/api/gomoku/stepdown",
    "/api/duel/create", "/api/duel/join", "/api/duel/arm", "/api/duel/click",
    "/api/spy/create", "/api/spy/join", "/api/spy/start", "/api/spy/again",
    "/api/spy/describe", "/api/spy/vote", "/api/spy/skip",
    "/api/draw/create", "/api/draw/join", "/api/draw/start", "/api/draw/next",
    "/api/draw/stroke", "/api/draw/guess", "/api/draw/react",
    "/api/ddz/state", "/api/mj/state",
    "/api/room/leave",
    "/api/chimp/start", "/api/chimp/clear", "/api/chimp/end",
    "/api/num/start", "/api/num/clear", "/api/num/end",
    "/api/seq/start", "/api/seq/clear", "/api/seq/end",
    "/api/mines/new", "/api/mines/click",
    "/api/rogue/new", "/api/rogue/state", "/api/rogue/play", "/api/rogue/discard",
    "/api/rogue/skip", "/api/rogue/shop", "/api/rogue/use", "/api/rogue/open_pack",
    "/api/rogue/reorder", "/api/rogue/dex", "/api/rogue/concede", "/api/rogue/decks",
    "/api/rogue/cc", "/api/rogue/items", "/api/rogue/items/buy",
    "/api/rogue/rewards", "/api/rogue/bossphase",
    "/api/farm/state", "/api/draw/word",
]
LEADERBOARD_BOARDS = ["gomoku", "duel", "spy", "draw", "ddz", "mj", "rx", "pts", "luck",
                      "luck&side=chou",
                      "chimp", "num", "seq", "mines", "mines&diff=beg", "mines&diff=exp",
                      "rogue", "rogue_hand", "rogue_cc", "rogue_stake", "rogue_chal"]

# 静态白名单 + 安全金丝雀：这些必须保持原状（重构不许碰到静态服务）
STATIC_PATHS = ["/", "/index.html", "/state.json", "/app.py", "/regress.py",
                "/data/spy_words.json", "/data/questions.json",
                "/vendor/alpine-dawn.css", "/stickers/01.webp"]


def shape(x):
    """递归形状：掩掉随机值，只留结构与稳定文本。
    字符串规则：含数字的字母数字段（uuid/房间号/时间戳/匿名尾缀）→ ID；
    剩余超 24 字符 → long；其余（中文文案、错误消息）原样保留。"""
    if isinstance(x, dict):
        return {k: shape(x[k]) for k in sorted(x)}
    if isinstance(x, list):
        return {"list": shape(x[0]) if x else None, "len": len(x)}
    if isinstance(x, bool):
        return "bool"
    if isinstance(x, (int, float)):
        return "num"
    if isinstance(x, str):
        s = re.sub(r"[A-Za-z0-9-]{3,}",
                   lambda m: "ID" if any(c.isdigit() for c in m.group()) else m.group(),
                   x)
        return s if len(s) <= 24 else "long"
    if x is None:
        return "null"
    return "other"


def unit_assertions():
    """数值规则断言（2026-11-07 拍板进基线；2026-11-08 R1/R2 改口径）：① 曲线兜底、
    ③ 正常局、② 越阈后的衰减值。

    直接调 gq/points.py 的纯函数，不经 HTTP 请求；body 存**原始数值**、不套 shape()——
    shape 会把所有数字压成 "num"，1→0 这种值漂移就抓不到了。确诊日期用 today()，
    保证 earn_nominal 不被跨天重置。R1 之后只有注册账号发分，这里必须绑 user。"""
    from gq.points import curve_award, grant_daily
    from gq.store import today

    rows = []

    def add(name, body):
        rows.append({"m": "ASSERT", "p": name, "status": "unit", "body": body})

    def curve_at(base, nominal):
        return curve_award({"earn_day": today(), "earn_nominal": base}, nominal)

    # ① 单人曲线兜底：500–750 档小额名义（旧版四舍五入成 0）至少 +1；750 之上维持 +1
    for base in (490, 500, 600, 749, 750):
        add("curve:base=%d,nominal=1" % base, {"award": curve_at(base, 1)})

    # ③ 正常局不受影响：名义 15（base 490）仍是 8，全新档案名义 15 仍是 15
    add("curve:base=490,nominal=15", {"award": curve_at(490, 15)})

    data = {"users": {"u": {"pass": "assert-normal"}}}
    first = grant_daily(data, "assert-normal", "gk", 15, 15, out={})
    rec = data["passes"]["assert-normal"]
    add("grant:正常局 nominal=15", {"award": first, "pts": rec["pts"],
                                  "earn_nominal": rec["earn_nominal"]})

    # ② R2：越过次数阈值不再发辛苦分 1，而是按曲线应得 ×0.3 向下取整；曲线名义照旧推进
    flag = {}
    data2 = {"users": {"u2": {"pass": "assert-cap"}}}
    grant_daily(data2, "assert-cap", "gk", 1, 15)          # 先正常用掉唯一一次
    rec2 = data2["passes"]["assert-cap"]
    nominal_before = rec2["earn_nominal"]
    award2 = grant_daily(data2, "assert-cap", "gk", 1, 15, out=flag)
    add("grant:次数用尽再玩一局", {"award": award2, "hardship": bool(flag.get("hardship")),
                              "count": rec2["gk"], "pts_delta": rec2["pts"] - 15,
                              "nominal_advanced": rec2["earn_nominal"] != nominal_before})
    return rows


def make_opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))


def request(opener, method, path, payload=None):
    url = BASE + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with opener.open(req, timeout=TIMEOUT) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return -1, str(e).encode("utf-8")


def parse_body(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        text = raw.decode("utf-8", "replace")
        return {"_raw": re.sub(r"\s+", " ", text)[:120]}


def prepare_tmp():
    if os.path.exists(TMP):
        shutil.rmtree(TMP)
    os.makedirs(TMP)
    for d in COPY_DIRS:
        # gq/ 刻意不带走 secrets_local.py：隔离实例与 regress 的 access_code()
        # 一起落占位符（或同一 env 值），真密钥绝不进 _tmp_regress/ 遗留目录
        ignore = shutil.ignore_patterns("secrets_local.py") if d == "gq" else None
        shutil.copytree(os.path.join(ROOT, d), os.path.join(TMP, d), ignore=ignore)
    for f in COPY_FILES:      # 文件在后拷：data/rogue_jokers.json 这类带目录的条目要父目录先就位
        shutil.copy2(os.path.join(ROOT, f), os.path.join(TMP, f))
    # 独立空状态：不复制 state.json / access.log，隔离实例自建


def start_server():
    global PORT, BASE
    if not PORT:  # 未显式指定就先挑一个空闲端口，杜绝僵尸实例截胡（见 PORT 处注释）
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        PORT = probe.getsockname()[1]
        probe.close()
    BASE = "http://127.0.0.1:%d" % PORT  # BASE 在导入期按初始 PORT 算过一次，必须重算
    env = dict(os.environ)
    env["PORT"] = str(PORT)
    env["HOST"] = "127.0.0.1"
    env["GQ_STATE"] = os.path.join(TMP, "state.json")
    env["GQ_PLAYLOG"] = os.path.join(TMP, "plays.db")
    with open(os.path.join(TMP, "server.log"), "wb") as log:
        proc = subprocess.Popen([sys.executable, "app.py"], cwd=TMP, env=env,
                                stdout=log, stderr=subprocess.STDOUT)
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", PORT), timeout=0.5):
                return proc
        except OSError:
            if proc.poll() is not None:
                break
            time.sleep(0.15)
    proc.kill()
    proc.wait()
    with open(os.path.join(TMP, "server.log"), encoding="utf-8", errors="replace") as log:
        raise RuntimeError("隔离实例启动失败，日志：\n" + log.read())


def access_code():
    """取与隔离实例同源的口令：直接 import TMP 拷贝里的 gq.auth 拿解析结果。

    密钥外置后 auth.py 里只有 _load_secret(...) 调用，正则扫源码字面量失效；
    隔离实例不带 secrets_local.py（见 copy_tree 的 ignore），所以这里 import
    TMP 拷贝得到的是占位符（或与本进程相同的 env 值），与实例实际生效值一致。
    """
    sys.path.insert(0, TMP)
    try:
        import gq.auth as auth_mod
        return auth_mod.ACCESS_CODE
    finally:
        sys.path.pop(0)


def run_suite():
    results = []
    opener = make_opener()
    code = access_code()

    # 0) 未带口令：任何路径都必须是逐字节一致的 401（伪装不改）
    st, raw = request(opener, "GET", "/api/state")
    results.append({"m": "GET", "p": "(无口令)/api/state", "status": st, "body": shape(parse_body(raw))})

    # 1) 带口令进站（cookie 落进 jar）
    st, raw = request(opener, "GET", "/?k=" + code)
    results.append({"m": "GET", "p": "/?k=<口令>", "status": st, "body": shape(parse_body(raw))})

    # 2) boot 拿匿名 pass，后续 POST 带上（能带多少带多少，400 也是确定性基线）
    st, raw = request(opener, "POST", "/api/pass/boot", {})
    boot = parse_body(raw)
    results.append({"m": "POST", "p": "/api/pass/boot", "status": st, "body": shape(boot)})
    ident = {}
    for key in ("pass", "sig", "pid"):
        if isinstance(boot, dict) and isinstance(boot.get(key), str):
            ident[key] = boot[key]

    def payload(extra=None):
        p = dict(ident)
        if extra:
            p.update(extra)
        return p

    # 3) 静态路径（含安全金丝雀）
    for p in STATIC_PATHS:
        st, raw = request(opener, "GET", p)
        results.append({"m": "GET", "p": p, "status": st,
                        "body": shape(parse_body(raw)) if st != 200 else {"_bytes": "ok"}})

    # 4) GET 接口 + leaderboard 全 board
    for p in API_PATHS:
        st, raw = request(opener, "GET", p)
        results.append({"m": "GET", "p": p, "status": st, "body": shape(parse_body(raw))})
    for b in LEADERBOARD_BOARDS:
        st, raw = request(opener, "GET", "/api/leaderboard?board=" + b)
        results.append({"m": "GET", "p": "/api/leaderboard?board=" + b, "status": st,
                        "body": shape(parse_body(raw))})

    # 5) 有意义的 POST 流（固定顺序，房间号等随机值已被掩码）
    #    先 create 拿真实房间号，后面的 join/move 用真号，覆盖更深一层
    codes = {}
    for game in ("gomoku", "duel", "spy", "draw", "ddz", "mj"):
        extra = {"name": "回归房"} if game != "spy" else {"name": "回归房", "n": 3}
        st, raw = request(opener, "POST", "/api/%s/create" % game, payload(extra))
        results.append({"m": "POST", "p": "/api/%s/create" % game, "status": st,
                        "body": shape(parse_body(raw))})
        body = parse_body(raw)
        if isinstance(body, dict) and isinstance(body.get("code"), str):
            codes[game] = body["code"]
        elif isinstance(body, dict) and isinstance(body.get("room"), str):
            codes[game] = body["room"]

    def rcode(game):
        return codes.get(game, "0000")

    flows = [
        ("/api/auth/register", {"id": "regress01", "pw": "pw123456", "name": "回归机器人"}),
        ("/api/auth/login", {"id": "regress01", "pw": "pw123456"}),
        ("/api/auth/login", {"id": "regress01", "pw": "wrong-pw"}),
        ("/api/quiz/done", {"card": "worker"}),
        ("/api/gacha/draw", {"n": 1}),
        ("/api/hide", {"home": ["quiz"]}),
        ("/api/message", {"text": "回归测试留言"}),
        ("/api/reaction/start", {}),
        ("/api/hb/grab", {}),
        ("/api/reaction", {"ms": 250, "name": "回归机器人"}),
        ("/api/gomoku/join", {"code": rcode("gomoku"), "name": "回归机器人"}),
        ("/api/gomoku/move", {"code": rcode("gomoku"), "x": 7, "y": 7}),
        ("/api/gomoku/chat", {"code": rcode("gomoku"), "text": "回归弹幕"}),
        ("/api/gomoku/leave", {"code": rcode("gomoku")}),
        ("/api/gomoku/takeover", {"code": rcode("gomoku")}),
        ("/api/gomoku/stepdown", {"code": rcode("gomoku")}),
        ("/api/gomoku/rematch", {"code": rcode("gomoku")}),
        ("/api/duel/join", {"code": rcode("duel"), "name": "回归机器人"}),
        ("/api/duel/arm", {"code": rcode("duel")}),
        ("/api/duel/click", {"code": rcode("duel"), "ms": 200}),
        ("/api/spy/join", {"code": rcode("spy"), "name": "回归机器人"}),
        ("/api/spy/describe", {"code": rcode("spy"), "text": "回归描述"}),
        ("/api/spy/vote", {"code": rcode("spy"), "to": "x"}),
        ("/api/spy/skip", {"code": rcode("spy")}),
        ("/api/draw/join", {"code": rcode("draw"), "name": "回归机器人"}),
        ("/api/draw/word", {"code": rcode("draw"), "word": ""}),
        ("/api/draw/stroke", {"code": rcode("draw"), "seq": 1, "points": [[1, 1], [2, 2]]}),
        ("/api/draw/guess", {"code": rcode("draw"), "text": "回归猜词"}),
        ("/api/ddz/join", {"code": rcode("ddz"), "name": "回归机器人"}),
        ("/api/ddz/start", {"code": rcode("ddz")}),
        ("/api/ddz/bid", {"code": rcode("ddz"), "score": 1}),
        ("/api/ddz/play", {"code": rcode("ddz"), "cards": [0]}),
        ("/api/room/leave", {"game": "ddz", "code": rcode("ddz")}),
        ("/api/mj/join", {"code": rcode("mj"), "name": "回归机器人"}),
        ("/api/mj/start", {"code": rcode("mj")}),
        ("/api/mj/act", {"code": rcode("mj"), "kind": "discard", "tile": 0}),
        ("/api/room/leave", {"game": "mj", "code": rcode("mj")}),
        ("/api/room/leave", {"code": rcode("draw")}),
        ("/api/message/edit", {"id": 1, "text": "回归编辑"}),
        ("/api/message/like", {"id": 1}),
        ("/api/comment", {"id": 1, "text": "回归评论"}),
        ("/api/comment/edit", {"cid": 1, "text": "回归改评"}),
        ("/api/comment/del", {"cid": 1}),
        ("/api/message/del", {"id": 1}),
        ("/api/chimp/start", {}),
        ("/api/chimp/clear", {"token": "x", "answer": [1, 2, 3, 4]}),
        ("/api/chimp/end", {"token": "x"}),
        ("/api/num/start", {}),
        ("/api/num/clear", {"token": "x", "answer": "0000"}),
        ("/api/num/end", {"token": "x"}),
        ("/api/seq/start", {}),
        ("/api/seq/clear", {"token": "x", "answer": [0, 1]}),
        ("/api/seq/end", {"token": "x"}),
        ("/api/mines/new", {"diff": "beg"}),
        ("/api/mines/click", {"token": "x", "x": 0, "y": 0}),
        # 肉鸽：无会话/无凭证的确定性错误面（new 走注册门禁 403，其余 404）
        ("/api/rogue/new", {}),
        ("/api/rogue/state", {"token": "x"}),
        ("/api/rogue/play", {"token": "x", "cards": []}),
        ("/api/rogue/discard", {"token": "x", "cards": []}),
        ("/api/rogue/skip", {"token": "x"}),
        ("/api/rogue/shop", {"token": "x", "action": "reroll"}),
        ("/api/rogue/use", {"token": "x", "uid": 1}),
        ("/api/rogue/open_pack", {"token": "x", "arg": 0}),
        ("/api/rogue/reorder", {"token": "x", "from": 0, "to": 1}),
        ("/api/rogue/dex", {}),
        ("/api/rogue/concede", {"token": "x"}),
        ("/api/rogue/decks", {}),
        ("/api/rogue/cc", {}),
        # 道具商城（ITEM）：列表 200（regress01 有通行证）；购买未知道具 400
        #（0 分买真道具也是 400，但「未知 id」的文案更稳，不随价格表漂移）
        ("/api/rogue/items", {}),
        ("/api/rogue/items/buy", {"id": "item_nope"}),
        # v4：rewards 匿名 403（需通行证身份）；bossphase 假 token 404
        ("/api/rogue/rewards", {}),
        ("/api/rogue/bossphase", {"token": "x"}),
    ]
    for p, extra in flows:
        st, raw = request(opener, "POST", p, payload(extra))
        results.append({"m": "POST", "p": p, "status": st, "body": shape(parse_body(raw))})

    # 6) 全体路径再各打一发"错方法"（GET 打 POST 面、POST 打 GET 面），默认分支也是基线
    for p in ["/api/state", "/api/pass/boot", "/api/gomoku/create", "/api/leaderboard"]:
        st, raw = request(opener, "GET", p)
        results.append({"m": "GET2", "p": p, "status": st, "body": shape(parse_body(raw))})

    # 7) 数值规则断言（用户批准的三条），值级比对、不经 shape 掩码
    results.extend(unit_assertions())

    return results


def main():
    save = "--save" in sys.argv
    check = "--check" in sys.argv
    force = "--force" in sys.argv
    if not save and not check:
        print("用法：python regress.py --save | --check [--force]")
        return 2

    prepare_tmp()
    proc = None
    try:
        proc = start_server()
        results = run_suite()
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    shutil.rmtree(TMP, ignore_errors=True)

    if save:
        if os.path.exists(BASELINE) and not force:
            print("基线已存在，加 --force 覆盖")
            return 2
        with open(BASELINE, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=1)
        print("基线已写入 %s（%d 条）" % (os.path.basename(BASELINE), len(results)))
        return 0

    with open(BASELINE, encoding="utf-8") as f:
        base = json.load(f)
    old = {(r["m"], r["p"]): r for r in base}
    new = {(r["m"], r["p"]): r for r in results}
    drift = 0
    for key in sorted(set(old) | set(new), key=lambda k: (k[0], k[1])):
        a, b = old.get(key), new.get(key)
        if a is None:
            print("新增：", key)
            drift += 1
        elif b is None:
            print("丢失：", key)
            drift += 1
        elif a["status"] != b["status"] or a["body"] != b["body"]:
            print("漂移：", key)
            print("   基线：", a["status"], json.dumps(a["body"], ensure_ascii=False)[:200])
            print("   现在：", b["status"], json.dumps(b["body"], ensure_ascii=False)[:200])
            drift += 1
    if drift:
        print("\n%d 处漂移，重构这一步不合入" % drift)
        return 1
    print("全对：%d 条接口行为与基线一致" % len(base))
    return 0


if __name__ == "__main__":
    sys.exit(main())
