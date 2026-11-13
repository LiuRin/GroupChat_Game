#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/rapfi_ab.py -- Rapfi 三配置循环赛:D3/D4/D5 两两互打,标定服务器真实棋力排序。

用途（2026-11-13）：服务器真实数据出现"难度梯度倒挂"（D4 执黑 1-6、D5 执黑 4-3），
让**同一份引擎二进制**按三个时限档（300ms/3000ms/12000ms，全单线程）两两互打、
先后手轮换，直接测出这台服务器上哪档配置棋力最强、难度阶梯是否成立。

用法（服务器项目根目录）：
    python3 tools/rapfi_ab.py                    # 默认每对 2 局（共 6 局，约 15~25 分钟）
    python3 tools/rapfi_ab.py --per-pair 3       # 每对 3 局更稳
    python3 tools/rapfi_ab.py --ms3 150 --ms4 1500 --ms5 6000   # 试别的时限组合

引擎二进制自动探测：GQ_RAPFI_BIN 环境变量 > vendor/rapfi/run-rapfi.sh（compat 服务器）
> 平台默认二进制。标准库实现，Python 3.8+ 可跑。协议要点见 docs/GOMOKU-AI.md
（0 基逗号坐标 / 冷启动先 START 循环等 OK / 不发 INFO rule）。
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

    def __init__(self, name, ms, cmd, cwd, match_info=False, th=1):
        self.name, self.ms = name, ms
        self.th = max(1, int(th))              # 线程数（INFO thread_num；1=不发，走 config 默认）
        self.match_info = match_info           # 是否喂 timeout_match/time_left（正确喂时）
        self.time_left = ms * 60.0             # 整局预算：60 手余量（match_info 模式用）
        self.times = []                        # 每手实际耗时（统计用）
        self.p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, encoding="utf-8", errors="replace", bufsize=1)
        self.q = queue.Queue()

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
        if self.th > 1:
            self._send("INFO thread_num {}".format(self.th))
        if self.match_info:
            # 正确喂时（2026-11-13 服务器 AI 假设：缺 timeout_match/time_left 会误导
            # rapfi 的整局时间分配，D5 实测每手只用预算一半）。整局预算=每手×60 手
            self._send("INFO timeout_match {}".format(int(self.time_left + self.ms * 5)))
            self._send("INFO time_left {}".format(int(self.time_left)))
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
        turn.times.append(dt)
        turn.time_left -= dt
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
    ap = argparse.ArgumentParser(description="Rapfi 三配置循环赛:D3/D4/D5 两两互打标定")
    ap.add_argument("--per-pair", type=int, default=2,
                    help="每对组合的局数（先后手各半轮换；3 对组合共 per-pair×3 局）")
    ap.add_argument("--ms3", type=int, default=300, help="D3 每手时限 ms")
    ap.add_argument("--ms4", type=int, default=3000, help="D4 每手时限 ms")
    ap.add_argument("--ms5", type=int, default=12000, help="D5 每手时限 ms")
    ap.add_argument("--th3", type=int, default=1, help="D3 线程数（>1 时下发 INFO thread_num）")
    ap.add_argument("--th4", type=int, default=1, help="D4 线程数")
    ap.add_argument("--th5", type=int, default=1, help="D5 线程数")
    ap.add_argument("--bin", default="", help="引擎命令覆盖（默认自动探测）")
    ap.add_argument("--match-info", action="store_true",
                    help="喂 INFO timeout_match/time_left（正确喂时；默认只发 timeout_turn，"
                         "与生产适配层一致——用于对照验证'缺整局时间字段导致 D5 分配不良'的假设）")
    args = ap.parse_args()

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cmd = autodetect_cmd(args.bin, repo_root)
    configs = [("D3", args.ms3, args.th3), ("D4", args.ms4, args.th4), ("D5", args.ms5, args.th5)]
    eprint("引擎命令: {} | 配置: {} | 每对 {} 局".format(
        " ".join(cmd), ", ".join("{}={}ms/{}T".format(n, m, t) for n, m, t in configs),
        args.per_pair))

    engs = {}
    for name, ms, th in configs:
        engs[name] = Engine("{}({}ms/{}T)".format(name, ms, th), ms, cmd, _ENG_CWD(cmd),
                        match_info=args.match_info, th=th)
    table = {engs[name].name: {"w": 0, "l": 0, "d": 0, "pts": 0.0} for name, _, _ in configs}

    pairs = [("D3", "D4"), ("D3", "D5"), ("D4", "D5")]
    gi = 0
    try:
        for a_name, b_name in pairs:
            for g in range(args.per_pair):
                # 先后手轮换：偶数局 a 执黑，奇数局 b 执黑
                eb, ew = (engs[a_name], engs[b_name]) if g % 2 == 0 else (engs[b_name], engs[a_name])
                t0 = time.time()
                winner, plies = play_game(gi, eb, ew)
                gi += 1
                loser = ew.name if winner == eb.name else eb.name
                if winner == "draw":
                    table[eb.name]["d"] += 1
                    table[ew.name]["d"] += 1
                    table[eb.name]["pts"] += 0.5
                    table[ew.name]["pts"] += 0.5
                else:
                    table[winner]["w"] += 1
                    table[winner]["pts"] += 1
                    table[loser]["l"] += 1
                eprint("[{} vs {}] 局 {}/{} | {} 先手 | {} 手 | 胜者={} | 用时 {:.0f}s".format(
                    a_name, b_name, gi, args.per_pair * len(pairs), eb.name, plies,
                    winner, time.time() - t0))
    except KeyboardInterrupt:
        eprint("\n手动中断，输出已完成局统计")
    finally:
        for eng in engs.values():
            eng.shutdown()

    eprint("\n===== 循环赛积分表（胜 1 / 平 0.5）=====")
    eng_by_name = {e.name: e for e in engs.values()}
    rank = sorted(table.items(), key=lambda kv: -kv[1]["pts"])
    for name, t in rank:
        eng = eng_by_name[name]
        ts = sorted(eng.times)
        avg = sum(ts) / len(ts) if ts else 0
        med = ts[len(ts) // 2] if ts else 0
        mx = ts[-1] if ts else 0
        eprint("{}: 积分 {:.1f} | 胜 {} 平 {} 负 {} | 每手 均 {:.2f}s / 中位 {:.2f}s / 最长 {:.2f}s（{} 手）".format(
            name, t["pts"], t["w"], t["d"], t["l"], avg, med, mx, len(ts)))
    top = rank[0][0] if rank else "-"
    eprint("\n结论: 本机上最强配置 = {}。若 D5(12s) 排名垫底或落后 D3/D4，".format(top)
           + "说明 2 vCPU 上深度搜索不划算（内存压力/算力摊薄），D5 档位应改用"
             "与排名靠前档位同级的时限，而不是堆时长。")
    eprint("提示: 本表是引擎对引擎的纯棋力标定，不含真人 playing 体验与服务器并发因素。")


def _ENG_CWD(cmd):
    """引擎工作目录必须含 config.toml 与权重（cmd 指向的文件所在目录）。"""
    return os.path.dirname(os.path.abspath(cmd[0]))


if __name__ == "__main__":
    main()


if __name__ == "__main__":
    main()
