#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/rapfi_ab.py -- Rapfi 自对弈 A/B 标定:D4(3s/1T) vs D5(12s/1T) 引擎对引擎打分。

用途（2026-11-13）：服务器真实数据出现"难度梯度倒挂"（D4 执黑 1-6、D5 执黑 4-3），
怀疑 12s/1T 在 2 vCPU 上不如 3s/1T。本脚本让**同一份引擎二进制**只按"每手时限"
不同分出两个进程自对弈，隔离纯时间预算变量，直接验证难度阶梯是否成立。

用法（服务器项目根目录）：
    python3 tools/rapfi_ab.py                # 默认 4 局（约 20~30 分钟）
    python3 tools/rapfi_ab.py --games 6      # 更多局
    python3 tools/rapfi_ab.py --ms4 300 --ms5 1000 --games 2   # 快速冒烟

引擎二进制自动探测：GQ_RAPFI_BIN 环境变量 > vendor/rapfi/run-rapfi.sh（compat 服务器）
> 平台默认二进制。标准库实现，Python 3.8+ 可跑。协议要点见 docs/GOMOKU-AI.md
（0 基逗号坐标 / 冷启动先 START / 不发 INFO rule）。
"""
import argparse
import os
import queue
import subprocess
import sys
import threading
import time

N = 15
GRACE = 25.0        # 读落子的宽限：预算之外加 NNUE 冷加载/慢盘余量
WIN_LEN = 5


def eprint(*a):
    print(*a, flush=True)


class Engine:
    """一个 rapfi 子进程实例。cmd 是完整命令（可为 compat 包装脚本）。"""

    def __init__(self, name, ms, cmd, cwd):
        self.name, self.ms = name, ms
        self.p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, encoding="utf-8", errors="replace", bufsize=1)
        self.q = queue.Queue()
        self.think_total = 0.0
        self.think_n = 0

        def pump(proc, q):
            for line in proc.stdout:
                q.put(line.rstrip("\n"))
            q.put(None)
        threading.Thread(target=pump, args=(self.p, self.q), daemon=True).start()
        self._send("START 15")
        # 启动播报（Load config 等）夹在 OK 之前，循环等到 OK 为止；/mnt 慢盘启动可要几十秒
        deadline = time.time() + 60.0
        while time.time() < deadline:
            line = self._readline(deadline)
            if line is None or self.p.poll() is not None:
                break
            if line == "OK":
                return
        raise OSError("{} 握手失败（START 未回 OK）".format(name))

    def _send(self, s):
        self.p.stdin.write(s + "\n")
        self.p.stdin.flush()

    def _readline(self, deadline):
        left = deadline - time.time()
        if left <= 0 or self.p.poll() is not None:
            return None
        try:
            line = self.q.get(timeout=max(0.05, left))
        except queue.Empty:
            return None
        return line.strip() if line is not None else None

    def move(self, board, me):
        """按 piskvork 协议请求一手；超时/错误/进程死返回 None（判负）。"""
        self._send("RESTART")
        self._send("INFO timeout_turn {}".format(self.ms))
        self._send("BOARD")
        for r in range(N):
            for c in range(N):
                v = board[r][c]
                if v:
                    self._send("{},{},{}".format(r, c, 1 if v == me else 2))
        self._send("DONE")
        deadline = time.time() + self.ms / 1000.0 + GRACE
        while True:
            line = self._readline(deadline)
            if line is None:
                eprint("  !! {} 超时/无声，判负".format(self.name))
                return None
            line = line.strip()
            if not line or line.startswith("MESSAGE") or line == "OK":
                continue
            if line.startswith("ERROR"):
                eprint("  !! {} 回 ERROR: {}".format(self.name, line))
                return None
            parts = line.split(",")
            if len(parts) == 2:
                try:
                    r, c = int(parts[0]), int(parts[1])
                except ValueError:
                    return None
                if 0 <= r < N and 0 <= c < N and board[r][c] == 0:
                    return (r, c)
                eprint("  !! {} 落子非法: {}".format(self.name, line))
                return None
            # 其他行继续等

    def shutdown(self):
        try:
            self._send("END")
            self.p.kill()
        except Exception:
            pass


def win_line(board, r, c):
    """(r,c) 是否构成 >=5 连（无禁手，长连也算胜）。"""
    color = board[r][c]
    for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
        run = 1
        for s in (1, -1):
            rr, cc = r + dr * s, c + dc * s
            while 0 <= rr < N and 0 <= cc < N and board[rr][cc] == color:
                run += 1
                rr += dr * s
                cc += dc * s
        if run >= WIN_LEN:
            return True
    return False


def play_game(idx, eng_black, eng_white):
    """打一局。返回 (胜方名|'draw', 手数)。棋盘 1=黑 2=白。"""
    board = [[0] * N for _ in range(N)]
    turn = eng_black   # 先手 = 黑
    for ply in range(N * N):
        me = 1 if turn is eng_black else 2
        t0 = time.time()
        mv = turn.move(board, me)
        dt = time.time() - t0
        turn.think_total += dt
        turn.think_n += 1
        if mv is None:
            return (eng_white if turn is eng_black else eng_black).name, ply + 1
        r, c = mv
        board[r][c] = me
        if win_line(board, r, c):
            return turn.name, ply + 1
        if ply + 1 >= N * N:
            return "draw", ply + 1
        turn = eng_white if turn is eng_black else eng_black
    return "draw", N * N


def autodetect_cmd(args_bin, repo_root):
    if args_bin:
        return [args_bin]
    vr = os.path.join(repo_root, "vendor", "rapfi")
    env = os.environ.get("GQ_RAPFI_BIN")
    if env:
        return [env]
    if os.name == "nt":
        return [os.path.join(vr, "pbrain-rapfi-windows-avx2.exe")]
    sh = os.path.join(vr, "run-rapfi.sh")       # compat 服务器：包装脚本自带新 glibc
    if os.path.exists(sh):
        return [sh]
    return [os.path.join(vr, "pbrain-rapfi-linux-clang-avx2")]


def main():
    ap = argparse.ArgumentParser(description="Rapfi D4 vs D5 自对弈标定")
    ap.add_argument("--games", type=int, default=4, help="总局数（黑白各半轮换）")
    ap.add_argument("--ms4", type=int, default=3000, help="D4 侧每手时限 ms")
    ap.add_argument("--ms5", type=int, default=12000, help="D5 侧每手时限 ms")
    ap.add_argument("--bin", default="", help="引擎命令覆盖（默认自动探测）")
    args = ap.parse_args()

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cmd = autodetect_cmd(args.bin, repo_root)
    eprint("引擎命令: {} | 每手时限: D4={}ms D5={}ms | 局数: {}".format(
        " ".join(cmd), args.ms4, args.ms5, args.games))

    eng4 = Engine("D4({}ms)".format(args.ms4), args.ms4, cmd, _ENG_CWD(cmd))
    eng5 = Engine("D5({}ms)".format(args.ms5), args.ms5, cmd, _ENG_CWD(cmd))
    score = {eng4.name: 0, eng5.name: 0, "draw": 0}

    try:
        for i in range(args.games):
            # 黑白轮换：偶数局 D4 执黑，奇数局 D5 执黑
            eb, ew = (eng4, eng5) if i % 2 == 0 else (eng5, eng4)
            t0 = time.time()
            winner, plies = play_game(i, eb, ew)
            score[winner] = score.get(winner, 0) + 1
            eprint("局 {}/{}: {} 先手 | {} 手 | 胜者={} | 用时 {:.0f}s | 比分 {}:{}(平 {})".format(
                i + 1, args.games, eb.name, plies, winner, time.time() - t0,
                score.get(eng4.name, 0), score.get(eng5.name, 0), score.get("draw", 0)))
    except KeyboardInterrupt:
        eprint("\n手动中断，输出已完成局统计")
    finally:
        eng4.shutdown()
        eng5.shutdown()

    eprint("\n===== 标定结果 =====")
    for eng in (eng4, eng5):
        avg = eng.think_total / eng.think_n if eng.think_n else 0
        eprint("{}: 胜 {} | 平均每手 {:.2f}s（{} 手）".format(
            eng.name, score.get(eng.name, 0), avg, eng.think_n))
    eprint("平局: {}".format(score.get("draw", 0)))
    d4w, d5w = score.get(eng4.name, 0), score.get(eng5.name, 0)
    if d5w > d4w * 2:
        eprint("结论: 12s/1T 显著强于 3s/1T，难度阶梯成立")
    elif d5w >= d4w:
        eprint("结论: 12s/1T 略强/持平于 3s/1T——服务器上优势有限，建议继续观察真人数据")
    else:
        eprint("结论: !! 12s/1T 反而更弱——梯度倒挂实锤，D5 需要另想出路（查内存/换权重）")


def _ENG_CWD(cmd):
    """引擎工作目录必须含 config.toml 与权重（cmd 指向的文件所在目录）。"""
    return os.path.dirname(os.path.abspath(cmd[0]))


if __name__ == "__main__":
    main()
