# -*- coding: utf-8 -*-
"""gq.games.gomoku_ai -- 五子棋人机模式 AI 决策层（2026-11-12 拍板）

与 mj_ai.py 同纪律：**纯决策模块，不改任何会话状态**——执行全在 gq.games.gomokuai。
两套大脑：

  D1/D2  内置 Python 启发式（本文件 _bot_move）：不用外部引擎，弱得可控。
         实测 rapfi 哪怕压到 100ms 一手对休闲玩家仍然碾压（深度 ~12 起步），
         直接用引擎做"入门档"做不出 90% 的目标胜率，所以低两档用真·弱 AI。
  D3-5   Rapfi 引擎（vendor/rapfi/，piskvork 协议子进程，NNUE，Gomocup 级）。
         同一引擎按每手时限分三档；不发 INFO rule → 默认加载 freestyle 无禁手
         权重（实测发任何 rule 都会切有禁手权重，别加）。

引擎进程模型：全局**单进程常驻 + 一把请求锁**。每次请求都 RESTART + 全量 BOARD
（piskvork 坐标 0 基逗号分隔），所以一个进程可以串行服务所有会话，状态零残留，
置换表命中还白赚；进程崩了下次请求自动重拉。D5 一手 12s，多局并发时自然排队
（上层 aiThinking 会转圈），2 核 2G 机器内存只养一份引擎。
"""
import os
import platform
import queue
import random
import subprocess
import threading
import time

from gq.store import ROOT

GOMOKU_N = 15


# ---------- 难度表（2026-11-12 拍板数值，⚖ 可调） ----------
# pts  = 未押注结算的名义分（走 grant_daily("gkai")，次数墙 15/天，曲线衰减）
# mult = 押注局净赚倍数（押 S 赢 → +S×mult；输 → 押金沉没；平 → 退押金）
#        倍数按"盈亏平衡 (1-p)/p + 风险溢价"标定：D3@50%→×2、D4@20%→×5、
#        D5@3~5%→×25（×8 的话 D5 数学期望 -0.55/注 = 纯坑钱，没人碰必胜级）。
# ms   = rapfi 每手思考时限；kind="py" 走内置启发式。
DIFFS = {
    1: {"name": "入门", "kind": "py", "ms": 0,     "pts": 2,   "mult": 0},
    2: {"name": "进阶", "kind": "py", "ms": 0,     "pts": 5,   "mult": 0},
    3: {"name": "对手", "kind": "rapfi", "ms": 300, "pts": 10,  "mult": 2, "th": 1},
    4: {"name": "高手", "kind": "rapfi", "ms": 3000, "pts": 30, "mult": 5, "th": 1},
    5: {"name": "必胜级", "kind": "rapfi", "ms": 3000, "msHard": 30000, "pts": 100,
        "mult": 5, "whiteMult": 50, "th": 1, "betClosed": True},
}
# betClosed（2026-11-13 用户拍板）：D5 押注暂关——倍数全按"D5 极强/白局趋零"标定,
# 实测高手执黑 57%/执白 50%（th=1 调强后可能回落）,不重新标定前关闸保经济;
# 白打工照常。重开条件:th=1 新版落地、高手打 20+ 局真实数据、按实测胜率重新定价。
# 倍数值保留在 DIFFS 里不清零,重开时去掉 betClosed 即恢复。
#
# D5 时限 12000→3000（2026-11-13 晚，自对弈实锤）：tools/rapfi_ab.py 三配置循环赛
# 本机两轮+服务器换先一轮一致显示 D3(300ms)≈D4(3s) > D5(12s)，补 timeout_match/
# time_left 也救不回来；每手耗时中位数揭示 D5 大部分手只花 0.1~0.3s（引擎早期退出），
# 名义 12 秒档实际按毫秒级在走，堆时长不产生棋力。D5 改与 D4 同档 3000ms，
# 靠 pts/战报/成就区分稀有度；msHard 深算档随押注暂关保留，若重开需先重测其价值。
# th = 引擎线程数（INFO thread_num，运行时逐请求下发）。
# 2026-11-13 二次反转：D5 双线程在 2 vCPU 服务器上实测反而弱于 D4 单线程
# （plays.db:D4 执黑 1-6、D5 执黑 4-3,与子雨"D4 更聪明/D5 智力不在线"体感一致）
# ——2T 与服务进程抢核 + SMP 开销,独占核机器上"2T 找到 1T 找不到的杀"的结论
# 不能平移到弱机。D5 回归单线程 12s（严格强于 D4 的 3s/1T）；
# 排障旋钮 GQ_HARD_TH 仍可单局试验 2T。
#
# mult / whiteMult / msHard（2026-11-13 两轮拍板）：
#   D5 原按"高手胜率 3~5%"标 ×25，实测高手执黑（AI 执白）胜率 ~50%（add_report
#   bug 吞掉的 2 局胜利截图 + 日志 2 负）→ 执黑削到 ×5（与 D4 同档，期望
#   +200/局、封顶 600/天）。执白=AI 执黑、理论必败方向，base ×50（用户估 5%
#   胜率，实测白局 0 胜）。
#   D5 押注局可选「深算 30 秒」（msHard，仅押注局可勾，白打工局无倍数语义）：
#   AI 每手 30s 更强，作为交换全场倍数 ×2（执黑 ×10 / 执白 ×100）。头奖越大
#   越依赖"白局胜率趋零"——盯 fb=0 的白局，真有人稳定 5% 再砍。
DRAW_RATE = 0.5    # 未押注平局按名义分减半
LOSE_PTS = 1       # 辛苦分（超限走 grant_repeat ×0.3 → 0，跟站内口径一致）
GKA_DAILY = 15     # gkai 渠道次数墙（对齐 gomoku 的 GK_DAILY=15）
BET_MIN = 10       # 押注下限（5 的倍数，对齐麻将底注口径）
BET_MAX = 100      # 押注上限（⚖ 拍板口：100 封顶时 D5 理论单日注水 7500，概率趋零）
BET_DAILY = 3      # 押注局次数闸（只数押注局；白打工局不占）
VOID_COMP = 10     # 押注局引擎故障作废的补偿分（2026-11-13 用户拍板：故障不是玩家的错，
                   # 白等一场还占次数；直接进 pts 不走曲线）
WHITE_BOOST = 2    # 执白后行奖励/倍数加成（2026-11-12 用户拍板：仅 D3-5 翻倍，D1/D2 不翻）
# 依据：引擎档执白胜率约减半，奖励×2 → 期望收益与执黑大致打平，纯放大方差；
# 低两档是弱 AI，执白并不"几乎必输"，翻倍会让「执白打 D1」变成最优刷分路线，故不翻。


def ai_move(board, me, diff, last=None, cfg=None):
    """入口：board 15×15 的 0/1/2（1=黑 2=白），me 是 AI 的子色（1/2），diff 1-5；
    cfg 缺省取 DIFFS[diff]，深算 30s 局由调用方传换过时限的副本。

    返回 (r, c)；失败（引擎失联等）返回 None，由调用方兜底。绝不修改 board。
    引擎调用在调用方线程里执行（gomokuai 的 AI worker 后台线程），本函数自己不加锁。"""
    # 空盘首手 = 天元：引擎空盘几乎必下这（实测多次全 7,7），跳过冷启动权重加载
    # 与长思考——服务器慢盘上这一手曾要 60~90s（c083fb6），没必要为必下的一手买单
    if all(v == 0 for row in board for v in row):
        return (7, 7)
    cfg = cfg or DIFFS.get(diff) or DIFFS[1]
    if cfg["kind"] == "py":
        return _bot_move(board, me, diff)
    return _rapfi_move(board, me, cfg)


# ---------- D1/D2 内置启发式 ----------
# 经典打分：对每个候选点，落子后沿 4 个方向数连长 + 开口，攻击分 + 防守分加权。
# 不做搜索，强度上限就是"能看到一步棋型"——D1 靠噪声+漏防压弱，D2 收紧。
_PTS = {(5, 0): 1000000, (5, 1): 1000000,            # 连五直接赢
        (4, 2): 50000, (4, 1): 8000,                  # 活四 / 冲四
        (3, 2): 6000, (3, 1): 300,                    # 活三 / 眠三
        (2, 2): 400, (2, 1): 40,
        (1, 2): 20, (1, 1): 2}
_DIRS = ((0, 1), (1, 0), (1, 1), (1, -1))


def _line_run(board, r, c, dr, dc, color):
    """假设 (r,c) 落 color 后，该方向上的连长与开口数。只读不改 board。"""
    n = GOMOKU_N
    run = 1
    opens = 0
    for s in (1, -1):
        rr, cc = r + dr * s, c + dc * s
        while 0 <= rr < n and 0 <= cc < n and board[rr][cc] == color:
            run += 1
            rr += dr * s
            cc += dc * s
        if 0 <= rr < n and 0 <= cc < n and board[rr][cc] == 0:
            opens += 1
    return run, opens


def _cell_score(board, r, c, color):
    """color 在 (r,c) 落子的棋型分：4 个方向求和（双活三/冲四活三会自然叠加出高分）。"""
    total = 0
    for dr, dc in _DIRS:
        run, opens = _line_run(board, r, c, dr, dc, color)
        if run >= 5:                 # 连五：开不开口都是赢，别按 (5,opens) 查表漏掉
            total += _PTS[(5, 0)]
        else:
            total += _PTS.get((run, opens), 0)
    return total


def _candidates(board):
    """已有子附近 2 格内的空点；空盘给天元。"""
    n = GOMOKU_N
    seen, out = set(), []
    has_stone = False
    for r in range(n):
        for c in range(n):
            if board[r][c] == 0:
                continue
            has_stone = True
            for dr in (-2, -1, 0, 1, 2):
                for dc in (-2, -1, 0, 1, 2):
                    rr, cc = r + dr, c + dc
                    if 0 <= rr < n and 0 <= cc < n and board[rr][cc] == 0 and (rr, cc) not in seen:
                        seen.add((rr, cc))
                        out.append((rr, cc))
    if not has_stone:
        return [(n // 2, n // 2)]
    return out


def _bot_move(board, me, diff):
    """内置启发式：score = 己方落子分 + 对方落子分×防守权重（×噪声）。

    D1 入门：防守权重 0.35 且 40% 概率整手不防（漏防才有 90% 目标胜率），
             大噪声让走法看着"像人"；己方能连五必拿（不然玩家看着都急）。
             2026-11-13 调弱：真实样本（1 局 33 手险胜 + 5 局游客全负）表明
             0.25/0.5 的 D1 太强，偏离 90% 目标，漏防率与噪声放宽一档。
    D2 进阶：防守 0.9，小噪声。两者都不做搜索，强度封顶在一步棋型。"""
    opp = 3 - me
    noise = (0.4, 1.6) if diff == 1 else (0.92, 1.08)
    defense = 0.35 if diff == 1 else 0.9
    skip_defense = diff == 1 and random.random() < 0.40
    best, best_s = None, -1.0
    for (r, c) in _candidates(board):
        my = _cell_score(board, r, c, me)
        df = 0 if skip_defense else _cell_score(board, r, c, opp)
        s = (my + df * defense) * random.uniform(*noise)
        # 己方连五无条件顶格，不允许噪声把它压过去
        if my >= _PTS[(5, 0)]:
            s += 10 ** 9
        if s > best_s:
            best, best_s = (r, c), s
    return best


# ---------- Rapfi 引擎适配（常驻单进程 + 请求锁 + 读超时强杀） ----------
_ENGINE = None          # subprocess.Popen，惰性建
_ENGINE_Q = None        # 每个引擎进程配套的 stdout 泵队列（读线程在 _eng_start 里拉起）
_ENG_LOCK = threading.RLock()   # 串行化所有请求；acquire 带 timeout，防卡死请求楔死全局
_ENG_DIR = os.path.join(ROOT, "vendor", "rapfi")


def _engine_bin():
    """按平台挑二进制；GQ_RAPFI_BIN 可整体覆盖（部署机 CPU 不支持 avx2 时换 sse 版）。"""
    env = os.environ.get("GQ_RAPFI_BIN")
    if env:
        return env
    return ("pbrain-rapfi-windows-avx2.exe" if platform.system() == "Windows"
            else "pbrain-rapfi-linux-clang-avx2")


def _eng_kill(reason):
    """杀引擎并留痕。触发场景：读超时 / 协议 ERROR / 进程死亡后的异常状态。

    必须杀干净而不是留着：超时的请求不知道引擎什么时候才吐完旧输出，管道会失配，
    下一次请求可能读到上一局的残行；而且卡死的请求曾把 _ENG_LOCK 握到永久
    （2026-11-13 服务器实况：D5 深算首手永久不落 = 一次引擎沉默被 readline
    无限阻塞放大成全局楔死）。句柄置 None = 「没有引擎」，下次请求自动重拉
    新进程新队列，游戏不断。"""
    global _ENGINE, _ENGINE_Q
    print("[gomokuai] engine killed: {}".format(reason), flush=True)
    try:
        _ENGINE.kill()
    except Exception:
        pass
    _ENGINE = None
    _ENGINE_Q = None


def _eng_start():
    """拉起引擎子进程并握手。cwd 必须 = vendor/rapfi（引擎从工作目录读 config.toml
    与权重）；exe 用绝对路径——Windows CreateProcess 不按 cwd 解析相对 exe 名。
    冷启动必须先发 START，否则后续一切命令都被 "No game has been started" 拒掉。
    stdout 由常驻泵线程转进队列——所有读取都带 deadline，绝不裸 readline。"""
    global _ENGINE, _ENGINE_Q
    _ENGINE = subprocess.Popen(
        [os.path.join(_ENG_DIR, _engine_bin())], cwd=_ENG_DIR,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", errors="replace", bufsize=1)
    _ENGINE_Q = queue.Queue()
    def _pump(proc, q):
        for line in proc.stdout:
            q.put(line.rstrip("\n"))
        q.put(None)                      # EOF 哨兵：进程死/管道断
    threading.Thread(target=_pump, args=(_ENGINE, _ENGINE_Q), daemon=True).start()
    deadline = time.time() + 15.0
    _eng_send("START 15")     # 握手：不发 START 引擎就永远不回 OK（实测踩坑）
    while time.time() < deadline:
        line = _eng_readline(deadline)
        if line is None:             # 超时/EOF：握手失败，杀掉重来
            _eng_kill("handshake timeout")
            raise OSError("rapfi handshake failed")
        if line == "OK":
            return
        if line.startswith("ERROR"):
            break
    raise OSError("rapfi handshake failed")


def _eng_send(line):
    _ENGINE.stdin.write(line + "\n")
    _ENGINE.stdin.flush()


def _eng_readline(deadline):
    """从泵队列取一行；deadline 内没等到 / EOF 都返回 None。这是引擎读取的唯一入口。"""
    left = deadline - time.time()
    if _ENGINE_Q is None or left <= 0:
        return None
    try:
        return _ENGINE_Q.get(timeout=left)
    except queue.Empty:
        return None


def _eng_read_move(deadline):
    """读到落子行（\\d+,\\d+）为止；ERROR / 进程死亡 / 超时都返回 None。
    引擎的 MESSAGE 播报行（搜索深度等）直接跳过。超时 = 引擎沉默（兼容运行时
    卡死/失配），直接杀进程让下次请求重拉——绝不带着失配管道继续用。"""
    while True:
        if time.time() >= deadline:
            _eng_kill("read timeout (no move by deadline)")
            return None
        if _ENGINE.poll() is not None:
            return None
        line = _eng_readline(deadline)
        if line is None:             # EOF 或等到超时
            _eng_kill("EOF / read timeout")
            return None
        line = line.strip()
        if not line or line.startswith("MESSAGE"):
            continue
        if line.startswith("ERROR"):
            _eng_kill("engine ERROR")   # 协议失配：杀干净防残行污染下一请求
            return None
        parts = line.split(",")
        if len(parts) == 2:
            try:
                r, c = int(parts[0]), int(parts[1])
                if 0 <= r < GOMOKU_N and 0 <= c < GOMOKU_N:
                    return (r, c)
            except ValueError:
                pass
            _eng_kill("unparseable move line: {!r}".format(line))
            return None
        # OK / 其他确认行：继续等落子行


def _rapfi_move(board, me, cfg):
    """一次引擎请求：RESTART 清盘 → 全量 BOARD → DONE → 读落子。cfg 取 ms/th。

    请求锁内完成全程（同一时刻只有一个会话在问引擎）；进程死亡自动重拉一次。
    失败返回 None（调用方兜底随机点，游戏不中断）。锁的获取也带超时——
    一个卡死的请求最多拖垮自己那 42s，不会再把全局 AI 楔死（2026-11-13 教训）。"""
    ms = cfg["ms"]
    if not _ENG_LOCK.acquire(timeout=ms / 1000.0 + 25.0):
        print("[gomokuai] engine lock busy, skip AI move (fallback)", flush=True)
        return None
    try:
        fresh = False
        if _ENGINE is None or _ENGINE.poll() is not None:
            try:
                _eng_start()
                fresh = True               # 冷引擎：首请求含 NNUE 权重加载，宽限加长
            except OSError:
                return None
        # 2026-11-13 服务器实测教训：慢盘 + 弱机上冷启动加载 10MB 权重要几十秒，
        # 42s 的统一 deadline 会把「合法的慢首手」误杀成作废（服务器上深算局第一手
        # 60~90s 是正常现象）。冷首手 +45s（深算局 = 30 思考 + 45 ≈ 75s），热态 +12s。
        deadline = time.time() + ms / 1000.0 + (45.0 if fresh else 12.0)
        try:
            _eng_send("RESTART")
            _eng_send("INFO timeout_turn {}".format(max(1, int(ms))))
            if cfg.get("th", 1) > 1:      # D5 双线程吃满 2 核（见 DIFFS.th 注释）
                _eng_send("INFO thread_num {}".format(int(cfg["th"])))
            _eng_send("BOARD")
            for r in range(GOMOKU_N):
                for c in range(GOMOKU_N):
                    v = board[r][c]
                    if v:
                        # piskvork 坐标 0 基逗号分隔；field 1=引擎己方 2=对方
                        _eng_send("{},{},{}".format(r, c, 1 if v == me else 2))
            _eng_send("DONE")
            return _eng_read_move(deadline)
        except OSError:
            # 管道断裂：进程已死，下次请求重拉
            _eng_kill("broken pipe")
            return None
    finally:
        _ENG_LOCK.release()
