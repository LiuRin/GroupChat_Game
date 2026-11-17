# -*- coding: utf-8 -*-
"""gq.games.gomokuai -- 五子棋·人机模式（单人 vs AI，服务端权威）

与 gq.games.gomoku（线上 PvP 房）并列的独立玩法：注册名 gomokuai，路由
/api/gomokuai/*，会话落 state.json（turn-based 可续局，同 gomoku 的 3 小时 TTL）。
AI 决策全在 gq.games.gomoku_ai（本文件只管流程/结算）。

流程：
  POST /api/gomokuai/new     {diff:1-5, color:black|white, bet:0|10..100} → {token, state}
  POST /api/gomokuai/move    {token, r, c} → {state, result?}
  POST /api/gomokuai/resign  {token} → {state, result?}
  GET  /api/gomokuai/state?token= → {state}

线程模型（关键）：AI 落子是后台 daemon 线程，**绝不持全局 LOCK 等引擎**——
D5 一手 12s，持锁等于全站所有游戏停摆。玩家落子请求立刻返回（aiThinking=true
前端转圈），worker 算完持锁落子+结算。进程重启丢线程没关系：state GET 里惰性
补踢（_ai_kick 的 token 不在 _JOBS 就补一发）。

押注（2026-11-12 拍板，仅 D3-5）：创建时**先扣押金托管**（exit/弃局/超时=认输，
押金沉没——中途跑路保押金会被"快输就关页面"白嫖）；赢退押金+押金×倍数、平退押金、
输沉没。赢利**直接进 pts、不走收益曲线**——"翻倍"是明确承诺，被曲线/降速偷偷打折
等于诈骗；注水风险由 BET_DAILY 次数闸 + BET_MAX 封顶压住（对齐麻将 I-11 下注闸思路）。
押注局照发难度奖励分（走 grant_daily 曲线）——对齐麻将"顺位分+底注结算并存"口径。
"""
import os
import random
import threading
import time
import uuid
from urllib.parse import parse_qs, urlparse

from gq.auth import pass_id
from gq.economy import record as economy_record
from gq.playlog import log_play
from gq.points import (add_report, check_ach, grant_daily, pass_display,
                       pass_record, st_inc)
from gq.registry import register
from gq.store import LOCK, load_state, registered_pass, save_state, today
from gq.games.gomoku import GOMOKU_N, win_line
from gq.games.gomoku_ai import (BET_DAILY, BET_MAX, BET_MIN, DIFFS, GKA_DAILY,
                                LOSE_PTS, DRAW_RATE, VOID_COMP, WHITE_BOOST, ai_move)

GKA_TTL = 3 * 3600     # 会话回收（对齐 gomoku 房间 3h：turn-based 值得续）
MAX_SESSIONS = 64      # 单人局没有房号竞争，纯防内存堆积

_JOBS = set()          # 正在算 AI 的会话 token（内存态；重启后靠 state GET 惰性补踢）
_JOB_LOCK = threading.Lock()


def _sessions(data):
    """取（必要时建）data["gomokuai"]["sessions"]，返回活引用。调用方必须持 LOCK。
    载入兼容契约：每次载入给旧会话补缺的机制字段（gka_ensure），对齐 rogue
    _sessions 里 ensure_hand_levels 的口径。"""
    store = data.setdefault("gomokuai", {})
    if not isinstance(store, dict):
        store = data["gomokuai"] = {}
    sessions = store.setdefault("sessions", {})
    if not isinstance(sessions, dict):
        sessions = store["sessions"] = {}
    for s in sessions.values():
        if isinstance(s, dict):
            gka_ensure(s)
    return sessions


# 载入兼容契约：可变默认值给**工厂**（每次补默认值新建一份，绝不共享同一容器）。
# 只补机制字段；token/pid/name/diff/color 是身份/开局定格字段，没有安全默认值，
# 缺了就是坏局，不在这里瞎猜。
_GKA_DEFAULTS = {
    "board": lambda: [[0] * GOMOKU_N for _ in range(GOMOKU_N)],
    "turn": "black", "status": "playing",
    "winner": None, "winline": None, "last": None, "moves": 0,
    "seq": 0,                     # worker 回来对不上就丢弃：AI 线程直接下标 s["seq"]
    "aiThinking": False,
    "result": None,               # 终局结算摘要（前端轮询读）
    "bet": 0,
}


def gka_ensure(s):
    """旧会话载入兜底：新代码给会话加字段后，旧局缺键在读侧直接下标处
    KeyError/500（实锤路径：AI 线程 `_ai_kick` 后 `_ai_worker` 里 s["seq"]、
    public_session 里 s["board"]/s["last"]——重启前开的旧局一进 AI 补踢就 500）。
    只补缺、绝不覆盖已有值，玩法数值与接口形状零变化。"""
    for k, v in _GKA_DEFAULTS.items():
        if k not in s:
            s[k] = v() if callable(v) else v
    return s


def _discard(data, sessions, key):
    s = sessions.pop(key)
    if s.get('status') == 'playing' and s.get('bet'):
        economy_record(data, 'gomokuai', Released=s['bet'], Recovered=s['bet'])


def _sweep(data, sessions):
    """惰性回收过期会话，未结算押金计为回收。"""
    now = time.time()
    expired = [k for k, s in sessions.items() if now - s.get("activity", 0) > GKA_TTL]
    for key in expired:
        _discard(data, sessions, key)
    return bool(expired)


def _cfg(diff):
    """取难度配置；旧数据里的 diff=5（已撤的 12s 档）映射到最高档，防 KeyError。"""
    return DIFFS.get(diff) or DIFFS[max(DIFFS)]


def new_session(name, diff, color, bet, pid):
    """新建一局（创建时锁内调用）：玩家 color 执子，AI 执另一色。"""
    now = time.time()
    return {
        "token": uuid.uuid4().hex, "pid": pid, "name": name,
        "diff": diff, "color": color, "bet": bet,
        "board": [[0] * GOMOKU_N for _ in range(GOMOKU_N)],
        "turn": "black", "status": "playing",
        "winner": None, "winline": None, "last": None, "moves": 0,
        "seq": 0,                     # 每次 apply 手数 +1：worker 回来对不上就丢弃
        "aiThinking": False,
        "created": now, "activity": now,
        "result": None,               # 终局结算摘要（前端轮询读）
    }


def public_session(s):
    """对外视图。aiColor 给前端画"对面是谁"（D4 固定 AI 黑/玩家白）。"""
    return {
        "token": s["token"], "diff": s["diff"], "diffName": _cfg(s["diff"])["name"],
        "color": s["color"], "aiColor": "black" if s["color"] == "white" else "white",
        "bet": s.get("bet", 0),
        "fixedColor": _cfg(s["diff"]).get("fixedColor") or None,
        "status": s["status"], "turn": s["turn"],
        "board": s["board"], "last": s["last"], "winner": s["winner"],
        "winline": s["winline"], "moves": s["moves"],
        "aiThinking": bool(s.get("aiThinking")),
        "result": s.get("result"),
    }


# ---------- 结算（必须在 LOCK 内、status 已置 over 后调用一次） ----------
def _win_mult(s, cfg):
    """押注赢的净赚倍数：执白用 whiteMult（缺省 mult×WHITE_BOOST）。

    2026-11-13 简化版：D3 执黑 ×5；D4 = 固定执白，whiteMult ×50（梦想头奖，
    当前 betClosed 暂关，重开按实测白局胜率定价）。"""
    if s.get("diff", 1) >= 3 and s.get("color") == "white":
        return cfg.get("whiteMult", cfg["mult"] * WHITE_BOOST)
    return cfg["mult"]


def _settle(data, s, outcome):
    """outcome 是玩家视角 win/lose/draw。幂等（settled 后 result 已在，不再发分）。

    押注结算（托管在创建时已扣）：
      win  → 退押金 + 押金×倍数（直接进 pts，不走曲线）
      draw → 退押金
      lose → 押金沉没（什么都不做）
    难度奖励分两种局都发（走 grant_daily 曲线+次数墙），对齐麻将口径。"""
    if s.get("result"):
        return
    diff = s["diff"]
    cfg = _cfg(diff)
    bet = s.get("bet", 0)
    pid = s.get("pid")
    gain, hardship = 0, False
    # 执白加成（2026-11-12 拍板）：仅 D3-4 且玩家执白时赢局奖励 ×2；
    # 白棋胜率远低于执黑（48 局人类数据），D1/D2 弱 AI 执白不算必输，不翻。
    boost = WHITE_BOOST if (diff >= 3 and s.get("color") == "white") else 1

    if pid and registered_pass(data, pid):
        rec = pass_record(data, pid)
        if bet:
            if outcome == "win":
                rec["pts"] = rec.get("pts", 0) + bet + bet * _win_mult(s, cfg)
            elif outcome == "draw":
                rec["pts"] = rec.get("pts", 0) + bet   # 平局退押金
            # lose：押金沉没（创建时已扣，这里无需动作）
            economy_record(data, 'gomokuai', Released=bet,
                           Issued=bet * _win_mult(s, cfg) if outcome == 'win' else 0,
                           Recovered=bet if outcome == 'lose' else 0)
        # 难度奖励：win 全额 / draw 减半 / lose 辛苦分——全走次数墙+曲线
        nominal = (cfg["pts"] * boost if outcome == "win"
                   else max(1, int(cfg["pts"] * DRAW_RATE)) if outcome == "draw"
                   else LOSE_PTS)
        flag = {}
        gain = grant_daily(data, pid, "gkai", GKA_DAILY, nominal, out=flag)
        hardship = bool(flag.get("hardship"))
        st_inc(rec, "gkai_" + ("w" if outcome == "win" else "l" if outcome == "lose" else "d"))
        if outcome == "win":
            # 分难度胜场埋点：成就判定用（gkai_d1~d4 普通成就 + gkai_d5_white 金铭牌，
            # 后者为历史 id 沿用，条件挂在新 D4=固定执白档的胜场）
            st_inc(rec, "gkai_w_d%d" % diff)
            if boost > 1:                       # 执白（D3-4）
                st_inc(rec, "gkai_w_d%d_white" % diff)
        check_ach(data, pid, rec)
        # 战报口径（2026-11-13 用户要求"打赢 AI 上战报"）：赢 D4 或押注局赢都上——
        # D3 白打工赢胜率不低会刷屏 feed（扫雷"中级以上才报"同款防刷屏思路），
        # 押注局有 3 局/天闸天然限频，带金额有故事性；执白局的（执白）前缀顺手带出加成。
        # 沿用 7aa6585 的教训：战报包 try/except，出错不许连累结算。
        if outcome == "win" and (diff >= 4 or bet):
            try:
                add_report(data, "{}{}击败了五子棋{}AI{}".format(
                    pass_display(data, pid) or s.get("name") or "无名氏",
                    "（执白）" if boost > 1 else "",
                    cfg["name"],
                    "（押 {} 分，净赚 +{}）".format(bet, bet * _win_mult(s, cfg)) if bet else "",
                ), pid)
            except Exception:
                pass
    bet_chg = (bet * _win_mult(s, cfg) if (bet and outcome == "win")
               else -bet if (bet and outcome == "lose") else 0)
    s["result"] = {"outcome": outcome, "gain": gain, "betChg": bet_chg,
                   "hardship": hardship}
    log_play("gomokuai", pid, s.get("name"), "{}-d{}".format(outcome, diff),
             gain + bet_chg, extra={"diff": diff, "bet": bet, "moves": s["moves"],
                                    "color": s.get("color"), "fb": s.get("fbCount", 0)})
    # extra.color：执白胜率校准用——按分难度×分颜色的真实胜率回校 boost/倍数
    # extra.fb：本局 AI 兜底(随机)手数——非 0 的对局不算 AI 真实力，分析时剔除


def _finish(data, s, winner_color, winline=None):
    """终局落账：置 over/winner/winline → 结算。winner_color 是落子颜色（None=满盘平）。"""
    s["status"] = "over"
    s["winner"] = winner_color
    s["winline"] = winline
    s["aiThinking"] = False
    if winner_color is None:
        outcome = "draw"
    else:
        outcome = "win" if winner_color == s["color"] else "lose"
    _settle(data, s, outcome)


# ---------- AI 调度 ----------
def _ai_color(s):
    return "black" if s["color"] == "white" else "white"


def _ai_kick(data, token):
    """轮到 AI 就踢 worker（调用方持 LOCK）。_JOBS 去重防双开；
    state GET 的惰性补踢也走这里（重启后 _JOBS 空，补踢自然生效）。"""
    sessions = _sessions(data)
    s = sessions.get(token)
    if (s is None or s["status"] != "playing"
            or s["turn"] != _ai_color(s)):
        return
    with _JOB_LOCK:
        if token in _JOBS:
            return
        _JOBS.add(token)
    s["aiThinking"] = True
    threading.Thread(target=_ai_worker, args=(token,), daemon=True).start()


def _fallback(board):
    """引擎失联兜底：last 附近 2 格随机一手（没有就全盘随机），游戏不中断。

    只给白打工局用——押注局引擎故障走 _void_game 作废退款，绝不给随机 AI
    送 ×5/×50/×100 的头奖（2026-11-13 用户拍板）。"""
    from gq.games.gomoku_ai import _candidates
    cands = _candidates(board)
    return random.choice(cands) if cands else None


def _void_game(data, s):
    """押注局引擎故障作废：退还押金与押注次数 + 10 分补偿，不结算胜负/成就/战报，log 记 void 供审计。

    与 _settle 严格分离：作废局不进胜率、不发难度分、不解锁成就——它根本不算一局。
    补偿 10 分（2026-11-13 用户拍板）：玩家白等一场还占了一次押注次数，故障不是他的错。"""
    s["status"] = "over"
    s["winner"] = None
    s["winline"] = None
    s["aiThinking"] = False
    bet = s.get("bet", 0)
    pid = s.get("pid")
    comp = VOID_COMP
    if pid and registered_pass(data, pid):
        rec = pass_record(data, pid)
        rec["pts"] = rec.get("pts", 0) + comp                  # 故障补偿（直接进，不走曲线）
        economy_record(data, 'gomokuai', Issued=comp, Released=bet)
        if bet:
            rec["pts"] = rec.get("pts", 0) + bet               # 押金退还
            rec["gkaiBetN"] = max(0, rec.get("gkaiBetN", 1) - 1)  # 次数也退还（故障不是玩家的错）
    s["result"] = {"outcome": "void", "gain": comp, "betChg": 0, "comp": comp,
                   "hardship": False}
    log_play("gomokuai", pid, s.get("name"), "void-d{}".format(s["diff"]), comp,
             extra={"diff": s["diff"], "bet": bet, "moves": s["moves"],
                    "fb": s.get("fbCount", 0)})


def _ai_worker(token):
    """后台算 AI 一手：快照（持锁）→ 思考（不持锁！）→ 落子结算（持锁）。

    seq 对不上（这期间玩家投降/会话被删/重来）就整手丢弃。
    引擎档两连败（重拉新引擎重算也不出招）才算引擎真挂：
      押注局 → 本局作废退款（不给随机 AI 送头奖）；白打工局 → 随机垫手续玩。"""
    try:
        with LOCK:
            data = load_state()
            s = _sessions(data).get(token)
            if s is None or s["status"] != "playing":
                return
            board = [row[:] for row in s["board"]]
            me = 1 if _ai_color(s) == "black" else 2
            diff, seq, last = s["diff"], s["seq"], s.get("last")
            cfg = _cfg(diff)
        # D1/D2 启发式毫秒级出解，睡一小会显得"像在想"，也避免棋盘刚画完就闪子
        if cfg["kind"] == "py":
            time.sleep(0.6 + random.random() * 0.9)
            mv = ai_move(board, me, diff, last, cfg)
        else:
            # 引擎档失败重试一次：杀掉的引擎下次请求自动重拉新进程，两连败才算真挂
            mv = None
            for attempt in (1, 2):
                mv = ai_move(board, me, diff, last, cfg)
                if mv is not None:
                    break
                print("[gomokuai] engine move failed (attempt {}): sess={} diff={}".format(
                    attempt, token[:8], diff), flush=True)
        used_fb = mv is None
        if used_fb:
            mv = _fallback(board)
            # 2026-11-13：兜底必须留痕——引擎失联时 AI 下的是随机棋，玩家会
            # "莫名赢了必胜级"，不留痕就会把引擎故障误判成 AI 太弱（复盘教训）
            print("[gomokuai] engine fallback: sess={} diff={} seq={}".format(
                token[:8], diff, seq), flush=True)
        if mv is None:
            return
        r, c = mv
        with LOCK:
            data = load_state()
            s = _sessions(data).get(token)
            if (s is None or s["status"] != "playing"
                    or s["seq"] != seq or s["turn"] != _ai_color(s)
                    or s["board"][r][c] != 0):
                return
            if used_fb and s.get("bet"):
                # 押注局引擎故障：作废退款——绝不给随机 AI 送头奖/成就/胜率
                _void_game(data, s)
                s["activity"] = time.time()
                save_state(data)
                return
            if used_fb:
                s["fbCount"] = s.get("fbCount", 0) + 1   # 结算时进 extra.fb，防"假胜局"污染胜率数据
            color = _ai_color(s)
            s["board"][r][c] = 1 if color == "black" else 2
            s["last"] = [r, c]
            s["moves"] += 1
            s["seq"] += 1
            line = win_line(s["board"], r, c)
            if line:
                _finish(data, s, color, line)
            elif s["moves"] >= GOMOKU_N * GOMOKU_N:
                _finish(data, s, None)
            else:
                s["turn"] = s["color"]   # 轮回玩家
                s["aiThinking"] = False
            s["activity"] = time.time()
            save_state(data)
    finally:
        with _JOB_LOCK:
            _JOBS.discard(token)


# ---------- 路由 ----------
def _check_bet(data, pid, diff, bet):
    """押注合法性：返回 None=OK，否则错误文案。押注局创建时计数+扣款都在调用处做。"""
    if bet == 0:
        return None
    if diff < 3:
        return "押注要从难度 3 开始（3 对手 / 4 必胜级）"
    if _cfg(diff).get("betClosed"):
        # 2026-11-13 拍板：最高档押注暂关——白局实测样本不足，按实测胜率重新定价
        # 后再开（DIFFS[4].betClosed 去掉即恢复）
        return "必胜级押注正在按实测强度重新校准，暂不开放（白打工局照常）"
    if not pid or not registered_pass(data, pid):
        return "押注局得先注册通行证（右上角注册，免费）"
    if not (BET_MIN <= bet <= BET_MAX and bet % 5 == 0):
        return "押注是 {}~{} 分、5 的倍数".format(BET_MIN, BET_MAX)
    rec = pass_record(data, pid)
    if rec.get("pts", 0) < bet:
        return "积分不够押这一注"
    if rec.get("gkaiBetDay") != today():
        rec["gkaiBetDay"] = today()
        rec["gkaiBetN"] = 0
    if rec.get("gkaiBetN", 0) >= BET_DAILY:
        return "今天押注局打满了（每天 {} 局），明天再来".format(BET_DAILY)
    return None


def gomokuai_new(h, payload):
    """开一局人机。押注局创建时即扣押金托管（弃局=认输，见模块头注释）。

    D4 是固定执子档（AI 黑 / 玩家白）：payload 里的 color 一律被服务端归一。"""
    diff = payload.get("diff")
    if not isinstance(diff, int) or diff not in DIFFS:
        diff = 1
    color = str(payload.get("color", "black"))
    if color not in ("black", "white"):
        color = "black"
    _fixed = _cfg(diff).get("fixedColor")
    if _fixed:                        # D4：玩家固定执白，忽略客户端选择
        color = _fixed
    bet = payload.get("bet") or 0
    if isinstance(bet, bool) or not isinstance(bet, int):
        bet = 0
    pid = pass_id(payload)
    name = str(payload.get("name", "")).strip()[:16] or "无名氏"
    with LOCK:
        data = load_state()
        sessions = _sessions(data)
        err = _check_bet(data, pid, diff, bet)
        if err:
            h._json({"error": err}, 400)
            return
        _sweep(data, sessions)
        while len(sessions) >= MAX_SESSIONS:      # 淘汰最久没动的
            oldest = min(sessions, key=lambda k: sessions[k].get("activity", 0))
            _discard(data, sessions, oldest)
        if pid:
            # 2026-11-13 实况 bug：手机端 S.PASS.name 未就绪时前端发兜底名「无名氏」，
            # 这里原样写进档案 → 覆盖注册真名 → 战报/成就播报全变「无名氏」
            # （pid 是真的，积分不受影响，纯显示污染）。规则：
            #   ① 兜底名「无名氏」不许覆盖任何已有名字；
            #   ② 档案名缺失或已被污染成「无名氏」时，用绑定账号的真名自愈，
            #      并把该 pid 历史战报里的「无名氏」前缀一并改写（含置顶金铭牌播报）。
            rec = pass_record(data, pid)
            _acct = ""
            for _u in (data.get("users") or {}).values():
                if (_u or {}).get("pass") == pid and _u.get("name"):
                    _acct = _u["name"]
                    break
            if _acct and rec.get("name") in (None, "", "无名氏"):
                rec["name"] = _acct
                for _r in (data.get("reports") or []):
                    _txt = _r.get("txt") or ""
                    if _r.get("pid") == pid and _txt.startswith("无名氏"):
                        _r["txt"] = _acct + _txt[len("无名氏"):]
            if name and name != "无名氏" and not rec.get("name"):
                rec["name"] = name
        s = new_session(name, diff, color, bet, pid)
        if bet:
            rec = pass_record(data, pid)
            rec["pts"] = rec.get("pts", 0) - bet   # 托管
            economy_record(data, 'gomokuai', Frozen=bet)
            rec["gkaiBetN"] = rec.get("gkaiBetN", 0) + 1
        sessions[s["token"]] = s
        if s["turn"] == _ai_color(s):   # 玩家执白：AI 执黑先走
            _ai_kick(data, s["token"])
        save_state(data)
    h._json({"token": s["token"], "state": public_session(s)})
    return


def gomokuai_move(h, payload):
    """玩家落子：合法则应用；五连/满盘当场结算，否则踢 AI worker。"""
    token = str(payload.get("token", ""))
    r, c = payload.get("r"), payload.get("c")
    if (not isinstance(r, int) or isinstance(r, bool)
            or not isinstance(c, int) or isinstance(c, bool)
            or not (0 <= r < GOMOKU_N and 0 <= c < GOMOKU_N)):
        h._json({"error": "这一手不在这张棋盘上"}, 400)
        return
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        if s["status"] == "over":
            h._json({"error": "这局已经结束了"}, 400)
            return
        if s["turn"] != s["color"]:
            h._json({"error": "AI 正在想，稍等它落完"}, 400)
            return
        if s["board"][r][c] != 0:
            h._json({"error": "这个位置已经有子了"}, 400)
            return
        color = s["color"]
        s["board"][r][c] = 1 if color == "black" else 2
        s["last"] = [r, c]
        s["moves"] += 1
        s["seq"] += 1
        line = win_line(s["board"], r, c)
        if line:
            _finish(data, s, color, line)
        elif s["moves"] >= GOMOKU_N * GOMOKU_N:
            _finish(data, s, None)
        else:
            s["turn"] = _ai_color(s)
            _ai_kick(data, token)
        save_state(data)
        h._json({"state": public_session(s)})
    return


def gomokuai_resign(h, payload):
    """投降=认输结算。押注局押金沉没——开局的托管承诺就是防跑路保押金。"""
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        if s["status"] == "over":
            h._json({"error": "这局已经结束了"}, 400)
            return
        _finish(data, s, _ai_color(s))
        s["activity"] = time.time()
        save_state(data)
        h._json({"state": public_session(s)})
    return


def gomokuai_state(h):
    """轮询入口 + AI 惰性补踢（重启后线程全没了，轮询把 AI 叫回来接着算）。"""
    qs = parse_qs(urlparse(h.path).query)
    token = qs.get("token", [""])[0]
    with LOCK:
        data = load_state()
        sessions = _sessions(data)
        if _sweep(data, sessions):
            save_state(data)
        s = sessions.get(token)
        if s is None:
            h._json({"error": "这一局不存在，或已经过期"}, 404)
            return
        # 惰性补踢：进行中且轮到 AI 却没人算（重启/线程意外死亡）→ 补一发
        if s["status"] == "playing" and s["turn"] == _ai_color(s):
            _ai_kick(data, token)
            save_state(data)
        h._json({"state": public_session(s)})
    return


register("gomokuai", routes={"new": gomokuai_new, "move": gomokuai_move,
                             "resign": gomokuai_resign},
         state_fn=gomokuai_state, room_game=False)
# 不是 room_game：不占房号、不进大厅房间列表（单人局本来就没有"房间"概念）
