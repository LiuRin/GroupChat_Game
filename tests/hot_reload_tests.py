# -*- coding: utf-8 -*-
"""data/*.json 热加载白盒测试（2026-11-16 热加载批）

不碰真实 data/：整个 data 目录复制进临时目录，再 monkeypatch gq.store /
gq.gacha 的路径常量到副本上。验证四件事：
  1. 热刷新后数据生效，且容器对象 id 不变（原地更新，from-import 的旧引用可见）
  2. 安全契约：旧 id 缺失（删题/删卡/删贴纸）→ 刷新被拒绝，数据保持原样
  3. 坏 JSON / 正在被写 → 不抛异常、沿用旧数据
  4. 1 秒节流真实生效（不重置节流戳的第二次调用是 no-op）
跑法：python tests/hot_reload_tests.py
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gq import gacha, store

PASS = 0
FAIL = 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS %s" % name)
    else:
        FAIL += 1
        print("FAIL %s" % name)


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="hotreload-")
DATA = os.path.join(TMP, "data")
shutil.copytree(os.path.join(ROOT, "data"), DATA)

# monkeypatch 数据源路径 → 临时副本（只改进程内模块全局，真实 data/ 零接触）
store.QUESTIONS = os.path.join(DATA, "questions.json")
store.PERSONALITIES = os.path.join(DATA, "personalities.json")
store.STICKERS = os.path.join(DATA, "stickers.json")
gacha.CONF_PATH = os.path.join(DATA, "gacha.json")


def poke():
    """重置 1 秒节流戳后强制刷新（测试专用：绕过节流直接干活）。"""
    store._refresh_last = 0.0
    store.refresh_master()


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


# 建立基线：首刷会重读副本（与启动时加载内容相同，只是把 mtime 缓存填上）
poke()

# a) 改 questions.json 追加一题 → 生效且原 list 对象不变
qs = read(store.QUESTIONS)
n_q0 = len(qs)
qid0 = id(store.QUESTIONS_DATA)
qs.append({"id": "qX1", "lane": "main", "q": "热加载测试追加题",
           "options": [{"text": "甲", "dims": ["worker"]},
                       {"text": "乙", "dims": ["gamer"]}]})
write(store.QUESTIONS, qs)
poke()
check("a1 追加题生效", len(store.QUESTIONS_DATA) == n_q0 + 1
      and store.QUESTIONS_DATA[-1]["id"] == "qX1")
check("a2 QUESTIONS_DATA 对象 id 不变（原地更新）", id(store.QUESTIONS_DATA) == qid0)

# 节流：不重置节流戳的紧跟调用必须是 no-op（两次调用间隔远小于 1 秒）
qs2 = read(store.QUESTIONS)
qs2[-1]["q"] = "节流窗口内不该生效的文案"
write(store.QUESTIONS, qs2)
store.refresh_master()
check("a3 1 秒节流生效（第二次调用 no-op）", store.QUESTIONS_DATA[-1]["q"] == "热加载测试追加题")
poke()  # 重置节流，让后续用例真正干活

# b) 删一题（旧 id 缺失）→ 拒绝，QUESTIONS_DATA 保持原样
qs = read(store.QUESTIONS)
qs = [q for q in qs if q["id"] != "q1"]
write(store.QUESTIONS, qs)
poke()
check("b1 删题被拒绝，题数不变", len(store.QUESTIONS_DATA) == n_q0 + 1)
check("b2 被删的旧题仍在内存里", any(q["id"] == "q1" for q in store.QUESTIONS_DATA))

# b3) 旧题重排（id 齐全但顺序变了）→ 同样拒绝：小测按序号对答案，重排必错位
qs = [dict(q) for q in store.QUESTIONS_DATA]
qs[0], qs[1] = qs[1], qs[0]
write(store.QUESTIONS, qs)
poke()
check("b3 旧题重排被拒绝（只允许尾部追加）",
      store.QUESTIONS_DATA[0]["id"] == "q1" and store.QUESTIONS_DATA[1]["id"] == "q2")

# c) 改 stickers.json 加一张 → STICKER_IDS/POOL/LABELS 原地更新，对象 id 不变
st = read(store.STICKERS)
n_s0 = len(st)
sid0, pool0, lab0, sdata0 = (id(store.STICKER_IDS), id(store.STICKER_POOL),
                             id(store.STICKER_LABELS), id(store.STICKER_DATA))
proto = dict(st[0])
proto.update({"id": "900", "label": "热加载测试卡", "rarity": "R", "file": "01.webp"})
st.append(proto)
write(store.STICKERS, st)
poke()
check("c1 新贴纸进图鉴", "900" in store.STICKER_IDS and len(store.STICKER_DATA) == n_s0 + 1)
check("c2 稀有度池原地更新", store.STICKER_POOL.get("R") and "900" in store.STICKER_POOL["R"])
check("c3 label 表原地更新", store.STICKER_LABELS.get("900") == "热加载测试卡")
check("c4 容器对象 id 不变", id(store.STICKER_IDS) == sid0
      and id(store.STICKER_POOL) == pool0 and id(store.STICKER_LABELS) == lab0)
check("c5 gacha._STICKER_RARITY 同步重算", gacha._STICKER_RARITY.get("900") == "R")
check("c6 容器对象 id 不变（含 STICKER_DATA）", id(store.STICKER_DATA) == sdata0)

# d) 改 gacha.json 改 cost → CONF 原地更新，cost() 立刻返回新值
conf = read(gacha.CONF_PATH)
pool_name = conf["default_pool"]
old_cost = conf["pools"][pool_name]["cost"]["1"]
confid0 = id(gacha.CONF)
conf["pools"][pool_name]["cost"]["1"] = old_cost + 5
write(gacha.CONF_PATH, conf)
poke()
_pn, ent = gacha.pool(pool_name)
check("d1 CONF 原地更新（对象 id 不变）", id(gacha.CONF) == confid0)
check("d2 cost() 立刻返回新值", gacha.cost(ent, 1) == old_cost + 5)

# e) 写一个坏的 JSON → refresh 不抛异常、旧数据保留
with open(store.QUESTIONS, "w", encoding="utf-8") as f:
    f.write("{oops 不是 JSON")
before = len(store.QUESTIONS_DATA)
try:
    poke()
    ok = True
except Exception as e:
    ok = False
    print("  异常：%r" % e)
check("e1 坏 JSON 不抛异常", ok)
check("e2 坏 JSON 后旧题库保留", len(store.QUESTIONS_DATA) == before)

# 附加：坏 JSON 之后把文件改回合法内容 → 又能正常刷新（mtime 再次变化）
qs = json.loads(json.dumps(store.QUESTIONS_DATA, ensure_ascii=False))
write(store.QUESTIONS, qs)
poke()
check("e3 修好文件后恢复刷新", len(store.QUESTIONS_DATA) == before)

# 附加：personalities 契约——删卡拒绝、加卡生效且 VALID_CARDS 跟着涨
ps = read(store.PERSONALITIES)
n_p0 = len(ps)
pid0 = id(store.VALID_CARDS)
pd = [p for p in ps if p["id"] != "worker"]
write(store.PERSONALITIES, pd)
poke()
check("p1 删角色卡被拒绝", "worker" in store.VALID_CARDS and len(store.TYPES_DATA) == n_p0)
ps.append({"id": "hotcard", "name": "热加载新卡", "lane": "main", "kind": "test"})
write(store.PERSONALITIES, ps)
poke()
check("p2 加角色卡生效", any(t["id"] == "hotcard" for t in store.TYPES_DATA)
      and "hotcard" in store.VALID_CARDS)
check("p3 VALID_CARDS 对象 id 不变", id(store.VALID_CARDS) == pid0)

# 附加：gacha.json 坏文件 → CONF 沿用旧值
with open(gacha.CONF_PATH, "w", encoding="utf-8") as f:
    f.write("[]")
try:
    poke()
    ok = True
except Exception as e:
    ok = False
    print("  异常：%r" % e)
check("g1 坏 gacha.json 不抛异常", ok and len(gacha.CONF["pools"]) >= 1)

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (PASS, PASS + FAIL))
sys.exit(1 if FAIL else 0)
