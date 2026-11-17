import json
import itertools
import random
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
QUESTIONS = os.path.join(ROOT, "data", "questions.json")
PERSONALITIES = os.path.join(ROOT, "data", "personalities.json")

with open(QUESTIONS, encoding="utf-8") as f:
    questions = json.load(f)
with open(PERSONALITIES, encoding="utf-8") as f:
    types = json.load(f)

# 单轴：群友特征卡（按真实群行为分 8 类，命中特征不点名，角色认领在留言板）
LANES = ("main",)
ids = [t["id"] for t in types]
lane_ids = {l: [t["id"] for t in types if t.get("lane") == l] for l in LANES}
errors = []

if len(ids) != len(set(ids)):
    errors.append("结果类型 id 有重复")

for t in types:
    if t.get("lane") not in LANES:
        errors.append("%s 的 lane 缺失或非法" % t.get("id"))
    if t.get("kind") not in ("signature", "crowd"):
        errors.append("%s 的 kind 缺失或非法" % t.get("id"))
    if t.get("kind") == "crowd" and not t.get("crowd"):
        errors.append("%s 是群像卡但缺 crowd 说明" % t.get("id"))
    if t.get("lane") == "main" and t.get("kind") != "signature":
        errors.append("%s 主轴却不是签名卡" % t.get("id"))
    if t.get("lane") == "hook" and t.get("kind") != "crowd":
        errors.append("%s 副轴却不是群像卡" % t.get("id"))
    for k in ("name", "subtitle", "badge", "flair", "color", "note", "claim", "fallback"):
        if not t.get(k):
            errors.append("%s 缺字段 %s" % (t.get("id"), k))

for q in questions:
    if q.get("lane") not in LANES:
        errors.append("%s 的 lane 缺失或非法" % q.get("id"))
        continue
    if len(q["options"]) != 4:
        errors.append("%s 选项数不是 4" % q["id"])
    seen = []
    for i, opt in enumerate(q["options"]):
        if not opt.get("dims"):
            errors.append("%s 第 %d 个选项没有 dims" % (q["id"], i + 1))
        for d in opt["dims"]:
            if d not in ids:
                errors.append("%s 出现未知 dims: %s" % (q["id"], d))
            elif d not in lane_ids.get(q["lane"], []):
                errors.append("%s 串轴：%s 属于另一条轴" % (q["id"], d))
            seen.append(d)
    if len(seen) != len(set(seen)):
        errors.append("%s 同一题内有重复 dims" % q["id"])


def grade(answers, qs, pool, last):
    score = {k: 0 for k in pool}
    for q, pick in zip(qs, answers):
        dims = q["options"][pick]["dims"]
        for d in dims:
            if d in score:
                score[d] += 1
    best = max(score.values())
    winners = [k for k in pool if score[k] == best]
    return last if len(winners) > 1 and last in winners else winners[0]


def last_of(qs, answers):
    return qs[-1]["options"][answers[-1]]["dims"][0]


print("题目总数:", len(questions), " 结果总数:", len(ids))

for lane in LANES:
    qs = [q for q in questions if q.get("lane") == lane]
    pool = lane_ids[lane]
    print("\n[%s] 题数 %d · 类型 %d (%s)" % (lane, len(qs), len(pool), ", ".join(pool)))
    if not qs or not pool:
        errors.append("[%s] 轴为空" % lane)
        continue

    appear = {k: 0 for k in pool}
    for q in qs:
        for d in {x for opt in q["options"] for x in opt["dims"] if x in pool}:
            appear[d] += 1
    print("  各类出现题数:", appear)
    need = min(3, len(qs))
    for k, n in appear.items():
        if n < need:
            errors.append("[%s] %s 只出现在 %d 题，少于 %d" % (lane, k, n, need))

    before = len(errors)
    for k in pool:
        answers = [next((i for i, o in enumerate(q["options"]) if k in o["dims"]), 0) for q in qs]
        got = grade(answers, qs, pool, last_of(qs, answers))
        if got != k:
            errors.append("[%s] 自洽性失败：全选 %s 却判成 %s" % (lane, k, got))
    print("  自洽性: 每类全选自己时都判为自己", "OK" if len(errors) == before else "FAIL")

    pairs = list(itertools.combinations(pool, 2))
    weak = []
    for a, b in pairs:
        split = 0
        for q in qs:
            ia = next((i for i, o in enumerate(q["options"]) if a in o["dims"]), None)
            ib = next((i for i, o in enumerate(q["options"]) if b in o["dims"]), None)
            if ia is not None and ib is not None and ia != ib:
                split += 1
        if split < 2:
            weak.append("%s / %s 仅 %d 题" % (a, b, split))
    if weak:
        errors.append("[%s] 两两区分度不足: %s" % (lane, "; ".join(weak)))
    print("  两两区分度: %d 对均至少被 2 题分开" % len(pairs), "OK" if not weak else "FAIL")

    random.seed(20261104)
    hits = {k: 0 for k in pool}
    for _ in range(2000):
        ans = [random.randrange(len(q["options"])) for q in qs]
        hits[grade(ans, qs, pool, last_of(qs, ans))] += 1
    missing = [k for k, n in hits.items() if n == 0]
    if missing:
        errors.append("[%s] 可达性失败，从未被测出: %s" % (lane, ", ".join(missing)))
    print("  随机 2000 次命中分布:", hits)
    print("  可达性:", "OK" if not missing else "FAIL")

# ---------- 架构卫生：游戏模块只准走系统层白名单（I-04 批次 A） ----------
# 系统/游戏隔离的强制线：gq/games/* 禁止 import app.py、禁止绕过系统层直连任何
# 未收编模块。白名单 = 六个系统模块 + gq.games 包内互引 + 标准库 + vendored mahjong。
import ast

_GAMES_DIR = os.path.join(ROOT, "gq", "games")
_SYSTEM_OK = {"gq.auth", "gq.store", "gq.points", "gq.economy", "gq.playlog", "gq.rooms",
              "gq.registry", "gq.games"}
_stdlib = getattr(sys, "stdlib_module_names", ())

_hygiene_errors = []
for _fn in sorted(os.listdir(_GAMES_DIR)):
    if not _fn.endswith(".py") or _fn.startswith("_"):
        continue
    _path = os.path.join(_GAMES_DIR, _fn)
    with open(_path, encoding="utf-8") as f:
        _tree = ast.parse(f.read(), _path)
    for _node in ast.walk(_tree):
        if isinstance(_node, ast.Import):
            _roots = [a.name for a in _node.names]
        elif isinstance(_node, ast.ImportFrom):
            _top = (("." * _node.level) + (_node.module or ""))
            _roots = [_top] if _top else []
            # 注意：from X import name 的 name 不展开——它通常是函数/常量，
            # 只有 import X.y 这种语句才查到子模块粒度
        else:
            continue
        for _mod in _roots:
            _root = _mod.split(".")[0]
            if _root in _stdlib or _root == "mahjong":
                continue
            if _root == "gq":
                if _mod in _SYSTEM_OK or _mod.startswith("gq.games"):
                    continue
                _hygiene_errors.append("%s: import %s 不在系统层白名单" % (_fn, _mod))
            elif _root == "app":
                _hygiene_errors.append("%s: 游戏 import app.py（循环依赖+越界，禁止）" % _fn)
            else:
                _hygiene_errors.append("%s: import %s 非标准库/系统层/vendor" % (_fn, _mod))
if _hygiene_errors:
    errors.extend(_hygiene_errors)
print("架构卫生:", "OK" if not _hygiene_errors else "FAIL",
      "（gq/games/* 只 import 系统层白名单 / stdlib / mahjong）")

# ---------- 农场经济配置 ----------
from gq.games.farm_core import validate_config as validate_economy_config

try:
    with open(os.path.join(ROOT, "data", "economy.json"), encoding="utf-8") as f:
        economy_errors = validate_economy_config(json.load(f))
except (OSError, ValueError) as e:
    economy_errors = ["经济配置读取失败：%s" % e]
errors.extend(economy_errors)
print("农场配置:", "OK" if not economy_errors else "FAIL")

if errors:
    print("\n校验未通过：")
    for e in errors:
        print("  -", e)
    sys.exit(1)
print("\n全部通过：结构 / 分轴 / 自洽性 / 两两区分度 / 可达性 / 架构卫生")
